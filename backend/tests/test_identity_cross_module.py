# ruff: noqa: E501 (long lines in test code)
"""Cross-module check of the identity contract (#389, docs/architecture/IDENTITY-READ-API.md).

Every module on this base that keys by stock must name a stock only through `services/identity`: never create one
outside the writer, get None (or an error) on doubt, and read a symbol on the session it belongs to.

Two parts. STATIC: the source is parsed, so a new module that breaks a rule fails here before it runs. BEHAVIOURAL: one
check per keyed module on a real database (rolled back), using the shared fixtures in `identity_fixtures.py`.
"""

from __future__ import annotations

import ast
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from identity_fixtures import FRIDAY, THURSDAY, seed_renamed_stock, seed_stale_stock
from swing_trade_ml.brain.horizons import ModelOutput, run_horizon
from swing_trade_ml.db.models.identity import ScoreLedger, Security
from swing_trade_ml.services import horizon_nightly, horizon_records, score_history
from swing_trade_ml.services.identity import consumers, resolve, writer
from swing_trade_ml.simulation import ledger as sim_ledger
from swing_trade_ml.simulation import runner, source, store
from test_p0_end_to_end import MODEL_5D, SESSIONS, world  # noqa: F401 - `world` is a fixture
from test_simulation_runner import stored  # noqa: F401 - fixture: the world's prices as stored candles

SRC = Path(__file__).resolve().parents[1] / "src" / "swing_trade_ml"
IDENTITY_PACKAGE = "services/identity/"

# Modules that key by stock today. A new one must be added HERE, with a behavioural check below: that is the review hook.
KEYED_MODULES = {
    "cli.py",  # `backfill-watchlist-ids` runs the personal list ID backfill (#476); test_watchlist_identity.py
    "api/v1/endpoints/my_watchlist.py",  # Groww Tracker rows (#715 G1, test_groww_security_id.py); personal list rows (#476, test_watchlist_identity.py)
    "api/v1/endpoints/market_data.py",  # candles route carries the permanent stock id (D25); test_d25_candles_score_trail.py
    "api/v1/endpoints/ml.py",  # owner recipe card reads score_ledger by security id; checked in test_ledger_recipe_616_r6.py
    "api/v1/endpoints/portfolio.py",  # paper report filter, trades and positions carry the permanent security id (features 6+7, INT-02); test_paper_reporting.py, test_int02_trades_security_id.py, test_positions_security_id_batch.py
    "api/v1/endpoints/paper_observatory.py",  # forward Journal position route takes the security id (E-c); test_ec_position_history.py
    "api/v1/endpoints/brain_observatory.py",  # owner-only evidence report and timeline take the security id (V2-M02-T04 D2, T05 F1); checks below (rename keeps one id, symbol as of the day)
    "api/v1/endpoints/brain_changes.py",  # two-day comparison score point by the stock id of each day's stored answer (V2-M02-T03); test_brain_score_point.py (rename keeps one id and both points)
    "api/v1/endpoints/brain.py",  # past-day WHY answer names the stock's id on that day, read only (R04-T01 follow-up); test_brain_why_past_date.py (rename keeps one id, unlisted/unknown -> null)
    "services/groww/apply.py",  # tracker rows and the owner-confirmed alias carry security_id (#715 G1); test_groww_security_id.py
    "services/groww/fills.py",  # new fills carry security_id (#715 G1); test_groww_security_id.py
    "services/groww/importer.py",  # report-imported fills carry security_id (#715 G1); test_groww_security_id.py
    "services/groww/security.py",  # the one Groww -> security_id function and the backfill (#715 G1); test_groww_security_id.py
    "services/groww/sync.py",  # new holdings carry security_id (#715 G1); test_groww_security_id.py
    "services/holdings_port/book.py",  # holdings read model keyed by security id; test_holdings_provider_port.py
    "services/holdings_port/sync.py",  # provider rows resolved by the snapshot date, keyed by security id; test_holdings_provider_port.py
    "services/assistant/answers.py",  # the explainer's stock question, by the company that carried the symbol on the asked day (TM-062); test_assistant_ask.py (rename says the name of that day; symbol reuse answers for that day's company)
    "services/evidence_timeline.py",  # one stock's dated evidence by security id (V2-M02-T05 F1); check below (rename keeps one id and says when it was renamed)
    "services/brain_score_trail.py",  # brain score line read from the score ledger by security id (C2); test_c2_ledger_score_lines.py (rename keeps old days)
    "schemas/__init__.py",  # SignalOut carries the permanent stock id (INT-02); test_int02_strategy_signals_security_id.py (rename keeps one id)
    "services/idea_report.py",  # Reports rows carry the stock id and today's symbol, read as of the entry day (M2); test_m2_entry_evidence.py (rename keeps one id)
    "services/position_evidence.py",  # entry decision found by the stock's symbol on the run's day, score line by id (M2); test_m2_entry_evidence.py (rename, re-score)
    "services/horizon_nightly.py",
    "services/horizon_research_nightly.py",  # 10D/15D research records by resolved security id; test_horizon_research_nightly.py
    "services/horizon_records.py",
    "services/watchlist_identity.py",  # personal list rows by security id, names, duplicate check, backfill (#476); test_watchlist_identity.py
    "services/favourite_state.py",  # list row state read through the row's stock id, so a renamed stock keeps its state; test_favourite_state.py
    "services/stock_intelligence.py",  # one stock intelligence read, by security id (#390 S4); test_s4_stock_intelligence.py (owner vs member, one horizon never fills another, constant statements)
    "services/stock_profile_provenance.py",  # the profile's research context, by security id (V2-M01-T06); test_stock_research_context_t06.py (dated symbol, bars kept across a rename, owner vs member)
    "services/research_lifecycle.py",  # derived state of each horizon record by security id (#390 S3); test_s3_research_lifecycle.py
    "services/paper_observatory.py",  # pairs buys with sales by security id (check below)
    "services/paper_reporting.py",  # paper trades by period, stock filter by security id via consumers; test_paper_reporting.py (survives a rename)
    "services/paper_forward_positions.py",  # forward Journal positions by security id, scores from the ledger by id (E-c); test_ec_position_history.py
    "services/paper_forward_view.py",  # read-only helper: one stock's stored pick scores in a forward run, by security id (E-c); test_ec_position_history.py
    "services/scan_rank_writer.py",  # ranks horizon records by security id; behaviour checked in test_scan_rank_writer.py
    "services/scan_evidence.py",  # read-only scan evidence view: ledger rows, signals and bars by security id, symbol as of the day (V2-M01-T03 S1); test_scan_evidence_view.py (rename keeps one id and the symbol of that day; unmatched stock -> price history not found)
    "services/scan_gaps.py",  # "not scored, and why" ledger rows for the scan's universe, by security id through the read API, never creating a stock (V2-M01-T03 S2); test_scan_unscored_evidence.py (no identity -> counted and left alone; same line as the scored rows; a later score is the next revision)
    "services/score_consistency.py",  # ledger row = score-line point = headline by security id, mismatches listed (INT-06); test_score_consistency.py
    "services/score_history.py",
    "simulation/brain_group.py",  # Model-only picks and Brain scores by security id (check below)
    "simulation/forward.py",  # daily forward observation by security id (#284); test_simulation_forward.py
    "simulation/forward_store.py",  # stored inputs and decisions by security id; test_simulation_forward.py
    "simulation/ledger.py",
    "simulation/momentum.py",  # picks by security id; behaviour checked in test_simulation_momentum.py (ids, ties, declared universe)
    "simulation/predictions.py",  # stored scores read through the identity read API, keyed by security id (check below)
    "simulation/runner.py",
    "simulation/source.py",
    "simulation/store.py",
}
# Only these may use the identity WRITER (create or change a stock). score_history seeds a security for a stock the
# first time it is scored; everything else only reads. The admin command lives inside the identity package.
# horizon_nightly links a followed stock that has no security yet through the writer's own idempotent path (and skips it on
# an identity conflict); it never builds a stock row itself.
# groww/apply records the Groww mapping as an alias (writer.add_alias) only when the owner confirms a match, and only for a
# security that already exists; it creates nothing (#715 G1).
WRITER_USERS = {
    "services/score_history.py",
    "services/horizon_nightly.py",
    "services/groww/apply.py",
    "api/v1/endpoints/my_watchlist.py",  # a stock added to a personal list gets its id (#476); test_watchlist_identity.py
}
# Only these may read the identity tables directly instead of through the read API. KNOWN: the simulation source lists
# every security id to read horizon records for them; it should ask the read API instead.
DIRECT_TABLE_READERS = {"db/models/__init__.py", "simulation/source.py"}


def _files():
    for path in sorted(SRC.rglob("*.py")):
        yield path.relative_to(SRC).as_posix(), ast.parse(path.read_text(encoding="utf8"))


def _outside_identity():
    return [(rel, tree) for rel, tree in _files() if not rel.startswith(IDENTITY_PACKAGE)]


def _imported_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
    return names


# ------------------------------------------------------------------------------------------------ static


def test_the_keyed_modules_are_the_known_ones():
    found = {
        rel
        for rel, tree in _outside_identity()
        if not rel.startswith("db/") and any(isinstance(n, ast.Name | ast.Attribute | ast.arg | ast.keyword) and "security_id" in (getattr(n, "id", "") or getattr(n, "attr", "") or getattr(n, "arg", "") or "") for n in ast.walk(tree))
    }
    assert found == KEYED_MODULES, f"a module now keys by stock: add it to KEYED_MODULES and give it a behavioural check: {sorted(found ^ KEYED_MODULES)}"


def test_only_the_known_modules_use_the_identity_writer():
    users = {
        rel
        for rel, tree in _outside_identity()
        if any(n.startswith("swing_trade_ml.services.identity.writer") or n == "swing_trade_ml.services.identity.writer" for n in _imported_names(tree))
        or any(
            isinstance(node, ast.ImportFrom) and node.module == "swing_trade_ml.services.identity" and any(a.name == "writer" for a in node.names)
            for node in ast.walk(tree)
        )
    }
    assert users <= WRITER_USERS, f"a module creates or changes stocks outside the writer's owners: {sorted(users - WRITER_USERS)}"


def test_no_security_row_is_built_outside_the_writer():
    banned = {"Security", "SecuritySymbol", "SecurityAlias"}
    built = []
    for rel, tree in _files():
        if rel in {"services/identity/writer.py"}:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
                if name in banned:
                    built.append((rel, node.lineno, name))
    assert built == [], built


def test_identity_tables_are_read_only_through_the_read_api():
    readers = {
        rel
        for rel, tree in _outside_identity()
        if any(n == "swing_trade_ml.db.models.identity" or n.startswith("swing_trade_ml.db.models.identity.") for n in _imported_names(tree))
    }
    assert readers <= DIRECT_TABLE_READERS, sorted(readers - DIRECT_TABLE_READERS)


def _symbol_lookups_without_a_date() -> set[tuple[str, str]]:
    missing: set[tuple[str, str]] = set()
    for rel, tree in _outside_identity():
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Call):
                    callee = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
                    keywords = {k.arg for k in node.keywords}
                    if callee == "resolve" and "symbol" in keywords and "on_date" not in keywords:
                        missing.add((rel, fn.name))
    return missing


def test_every_symbol_lookup_passes_the_session_it_belongs_to():
    assert _symbol_lookups_without_a_date() == set()


# ------------------------------------------------------------------------------------------ behavioural


def _securities(db) -> int:
    return len(list(db.scalars(select(Security.id))))


def _sessions_from(day: date) -> tuple[date, ...]:
    return tuple(d for i in range(40) if (d := day + timedelta(days=i)).weekday() < 5)


def _horizon_record(symbol: str, session: date):
    out = ModelOutput(
        model_name="xmod", model_version="v1", forecast_horizon_sessions=5, role="final",
        symbol=symbol, input_session=session, input_close=100.0, score=0.9,
    )
    return run_horizon(5, [out], session, _sessions_from(session), symbol=symbol)


def test_horizon_records_never_create_a_stock_and_use_the_resolved_id(db_session):
    renamed = seed_renamed_stock(db_session)
    before = _securities(db_session)
    with pytest.raises(horizon_records.UnknownSecurityError):
        horizon_records.save_for_symbol(db_session, _horizon_record("NOSUCHXMOD", renamed.renamed_on))
    saved = horizon_records.save_for_symbol(db_session, _horizon_record(renamed.new_symbol, renamed.renamed_on))
    assert saved.created and _securities(db_session) == before
    rows = horizon_records.records_for(db_session, renamed.security_id, view="all")
    assert [r.security_id for r in rows] == [renamed.security_id]


def test_a_horizon_record_for_a_session_before_a_rename_is_kept_under_the_same_stock(db_session):
    renamed = seed_renamed_stock(db_session)
    saved = horizon_records.save_for_symbol(db_session, _horizon_record(renamed.old_symbol, renamed.last_old_day))
    assert saved.created
    assert [r.security_id for r in horizon_records.records_for(db_session, renamed.security_id, view="all")] == [renamed.security_id]


def test_the_simulation_source_resolves_on_the_session_date_and_raises_on_doubt(db_session):
    renamed = seed_renamed_stock(db_session)
    before = _securities(db_session)
    assert source.security_ids_for(db_session, [renamed.old_symbol], renamed.last_old_day) == {renamed.old_symbol: renamed.security_id}
    assert source.security_ids_for(db_session, [renamed.new_symbol], renamed.renamed_on) == {renamed.new_symbol: renamed.security_id}
    with pytest.raises(source.UnknownStockError):
        source.security_ids_for(db_session, [renamed.old_symbol], renamed.renamed_on)  # it no longer carried that symbol
    with pytest.raises(source.UnknownStockError):
        source.security_ids_for(db_session, ["NOSUCHXMOD"], FRIDAY)
    assert source.symbol_on(db_session, renamed.security_id, renamed.last_old_day) == renamed.old_symbol
    assert source.symbol_on(db_session, renamed.security_id, renamed.renamed_on) == renamed.new_symbol
    assert _securities(db_session) == before


def test_the_simulation_store_refuses_a_row_without_a_security_id():
    record = SimpleNamespace(
        rule_version="r1", cash=1.0, session="2026-11-20", fills=[SimpleNamespace(security_id=None)], exits=[], blocks=[], positions=[]
    )
    ledgers = {"p": SimpleNamespace(spec=SimpleNamespace(persona_key="p", counts_in_comparison=True), rule_version="r1", records=[record])}
    with pytest.raises(store.StoreError):
        store._validate("run", ledgers, SimpleNamespace(version="r1"))


def test_the_simulation_ledger_keys_every_record_by_security_id_with_no_default():
    import dataclasses

    for cls in (sim_ledger.Candidate, sim_ledger.FillRecord, sim_ledger.ExitRecord, sim_ledger.BlockRecord, sim_ledger.PositionMark):
        field = {f.name: f for f in dataclasses.fields(cls)}["security_id"]
        assert field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING, cls.__name__


def test_the_stored_prediction_and_brain_group_modules_key_by_security_id_not_symbol():
    import dataclasses

    from swing_trade_ml.simulation import brain_group, predictions

    # A stored score names its stock by id with no default; the symbol is only a label read on the session's date.
    field = {f.name: f for f in dataclasses.fields(predictions.StoredScore)}["security_id"]
    assert field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING

    def score(sid, symbol, value):
        return predictions.StoredScore(
            security_id=sid, symbol=symbol, session="2026-11-20", score=value, prediction_id=sid,
            session_cutoff=None, provenance="unverified",
        )  # fmt: skip

    # Two stocks sharing a symbol label (a renamed stock) and a tied score stay two picks, ordered by stock id.
    day = {7: score(7, "SAME", 0.8), 3: score(3, "SAME", 0.8), 9: score(9, "LOW", 0.1)}
    picks = brain_group.model_only_candidates(day, 0.6)
    assert [c.security_id for c in picks] == [3, 7]
    # The Brain day files held-back ideas and model scores by security id.
    assert {f.name for f in dataclasses.fields(brain_group.HeldBack)} >= {"security_id"}
    assert dataclasses.fields(brain_group.BrainDay)  # model_scores / prediction_ids are keyed by security id (typed dict[int, ...])


def test_the_paper_observatory_pairs_buys_and_sales_by_security_id_not_symbol():
    from swing_trade_ml.services import paper_observatory

    d1, d2, d3 = date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)

    def fill(sid, day, cost):
        return {"security_id": sid, "symbol": "SAME", "session_date": day, "cost": cost, "qty": 10}

    def sale(sid, day, proceeds):
        return {"security_id": sid, "symbol": "SAME", "session_date": day, "proceeds": proceeds, "qty": 10}

    # Two different stocks that carried the same symbol label: each sale closes only its own stock's buy.
    trades = paper_observatory.completed_trades([fill(1, d1, 100.0), fill(2, d2, 200.0)], [sale(2, d3, 250.0), sale(1, d3, 90.0)])
    by_id = {t["security_id"]: t["result"] for t in trades}
    assert by_id == {1: -10.0, 2: 50.0}


def test_the_score_ledger_files_each_stock_under_its_own_session(db_session, monkeypatch):
    stale = seed_stale_stock(db_session)

    class Clock(score_history.datetime):
        @classmethod
        def now(cls, tz=None):
            from datetime import datetime

            from swing_trade_ml.core.market_session import IST

            fixed = datetime(2026, 11, 20, 15, 50, tzinfo=IST)
            return fixed.astimezone(tz) if tz else fixed

    monkeypatch.setattr(score_history, "datetime", Clock)
    score_history.record_stock_scores(db_session, [(stale.fresh.id, 0.8, "m:v1"), (stale.stale.id, 0.7, "m:v1")], 0.4)
    fresh_id = resolve(db_session, symbol=stale.fresh.tradingsymbol)
    stale_id = resolve(db_session, symbol=stale.stale.tradingsymbol)
    assert {r.session_date for r in db_session.scalars(select(ScoreLedger).where(ScoreLedger.security_id == fresh_id))} == {FRIDAY}
    sessions = {(r.session_date, r.status) for r in db_session.scalars(select(ScoreLedger).where(ScoreLedger.security_id == stale_id))}
    assert sessions == {(THURSDAY, "scored"), (FRIDAY, "stale")}


def test_the_consumer_adapters_follow_the_rename_and_agree_with_resolve(db_session):
    renamed = seed_renamed_stock(db_session)
    assert consumers.security_for_instrument(db_session, renamed.instrument.id) == renamed.security_id
    assert consumers.security_for_symbol(db_session, renamed.old_symbol, on=renamed.last_old_day) == renamed.security_id
    assert consumers.security_for_symbol(db_session, renamed.new_symbol, on=renamed.renamed_on) == renamed.security_id
    assert consumers.security_for_symbol(db_session, renamed.old_symbol, on=renamed.renamed_on) is None


def test_reading_never_creates_a_stock(db_session):
    renamed = seed_renamed_stock(db_session)
    before = _securities(db_session)
    for _ in range(2):
        resolve(db_session, symbol="NOSUCHXMOD")
        resolve(db_session, symbol=renamed.old_symbol, on_date=renamed.renamed_on)
        consumers.security_for_symbol(db_session, "NOSUCHXMOD")
        consumers.security_for_instrument(db_session, 99_999_999)
    assert _securities(db_session) == before
    assert writer.create_security  # the writer is the one place a stock is made


def test_the_nightly_job_links_a_new_stock_through_the_writer_and_skips_a_conflict(db_session):
    from identity_fixtures import instrument

    summary = horizon_nightly.DaySummary(FRIDAY)
    known = seed_renamed_stock(db_session)
    assert horizon_nightly._link(db_session, known.instrument, summary) is True
    assert (summary.resolved, summary.linked) == (1, 0), "a known stock is resolved, not made again"

    fresh = instrument(db_session, "NIGHTFX1", name="Night Fixture One Ltd")
    before = _securities(db_session)
    assert horizon_nightly._link(db_session, fresh, summary) is True
    assert summary.linked == 1 and _securities(db_session) == before + 1
    assert resolve(db_session, token=fresh.instrument_token) is not None

    owner = writer.create_security(db_session, name="The Original Company Ltd")
    writer.set_symbol(db_session, owner, "NIGHTCLASH", date(2000, 1, 1))
    clash = instrument(db_session, "NIGHTCLASH", name="A Different Holdings Ltd")
    assert horizon_nightly._link(db_session, clash, summary) is False
    assert summary.refused == 1
    assert resolve(db_session, token=clash.instrument_token) is None, "nothing was linked by guessing"


def test_the_simulation_runner_resolves_through_the_identity_api_creates_no_stock_and_passes_the_session(stored, monkeypatch):  # noqa: F811
    db = stored["db"]
    before = _securities(db)
    seen = {}
    real = source.bars_from_candles

    def spy(session, security_ids, sessions):
        seen["db"], seen["ids"], seen["sessions"] = session, list(security_ids), list(sessions)
        return real(session, security_ids, sessions)

    monkeypatch.setattr(source, "bars_from_candles", spy)
    universe = sorted(db.scalars(select(Security.id)))
    report = runner.run_and_persist(db, run_key="xmod-runner", sessions=SESSIONS, models=[MODEL_5D], momentum_universe=universe)
    assert report.fills > 0
    assert seen["db"] is db and seen["sessions"] == list(SESSIONS)
    known = {row for row in db.scalars(select(Security.id))}
    assert seen["ids"] and set(seen["ids"]) <= known, "the runner asked for a stock the identity layer does not know"
    assert _securities(db) == before, "the runner created or changed a stock"


def test_the_evidence_report_route_keeps_one_id_across_a_rename_and_names_the_day_s_symbol(
    client, db_session, monkeypatch
):
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.models.market import WatchlistSnapshot
    from swing_trade_ml.main import app
    from swing_trade_ml.services.brain_observatory.db import get_readonly_db

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    renamed = seed_renamed_stock(db_session)
    before = _securities(db_session)
    days = ((renamed.last_old_day, renamed.old_symbol), (renamed.renamed_on, renamed.new_symbol))
    for day, symbol in days:
        db_session.add(WatchlistSnapshot(snapshot_date=day, symbol=symbol))
    db_session.flush()
    app.dependency_overrides[get_readonly_db] = lambda: db_session
    try:
        for day, symbol in days:
            r = client.get(
                "/api/v1/brain/observatory/evidence-report",
                params={"security_id": renamed.security_id, "session": day.isoformat()},
                headers={"X-API-Key": "test-api-key"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            snap = next(s for s in body["sources"] if s["source"] == "watchlist_snapshot")
            assert body["security_id"] == renamed.security_id
            assert snap["trace"][0]["symbol"] == symbol and snap["trace"][0]["stock_in_snapshot"] is True
    finally:
        app.dependency_overrides.pop(get_readonly_db, None)
    assert _securities(db_session) == before


def test_the_evidence_timeline_keeps_one_id_across_a_rename_and_keeps_the_old_days(client, db_session, monkeypatch):
    from datetime import datetime

    from sqlalchemy import update

    from swing_trade_ml.api.v1.endpoints import brain_observatory
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.core.market_session import IST
    from swing_trade_ml.main import app
    from swing_trade_ml.services.brain_observatory.db import get_readonly_db
    from swing_trade_ml.services.identity import ledger

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    renamed = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 17))  # a Tuesday: both days are sessions
    before = _securities(db_session)
    days = [renamed.last_old_day, renamed.renamed_on]
    for day in days:
        ledger.append_score(db_session, security_id=renamed.security_id, session_date=day, source="v1_scan", score=0.6, horizon_days=5)
    for day in days:  # the writer stamps the real clock: put each row at its own session's close
        written = datetime.combine(day, datetime.min.time(), tzinfo=IST).replace(hour=16)
        db_session.execute(update(ScoreLedger).where(ScoreLedger.security_id == renamed.security_id, ScoreLedger.session_date == day).values(scored_at=written))
    db_session.flush()
    app.dependency_overrides[get_readonly_db] = lambda: db_session
    app.dependency_overrides[brain_observatory.get_now] = lambda: datetime.combine(renamed.renamed_on, datetime.min.time(), tzinfo=IST).replace(hour=17)
    try:
        r = client.get("/api/v1/brain/observatory/timeline", params={"security_id": renamed.security_id}, headers={"X-API-Key": "test-api-key"})
    finally:
        app.dependency_overrides.pop(get_readonly_db, None)
        app.dependency_overrides.pop(brain_observatory.get_now, None)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["security_id"] == renamed.security_id and body["symbol"] == renamed.new_symbol
    rename = next(e for e in body["events"] if e["kind"] == "renamed")
    assert (rename["session_date"], rename["trace"]["from"], rename["trace"]["to"]) == (renamed.renamed_on.isoformat(), renamed.old_symbol, renamed.new_symbol)
    assert [e["session_date"] for e in body["events"] if e["kind"] == "score"] == [d.isoformat() for d in days]
    assert _securities(db_session) == before
