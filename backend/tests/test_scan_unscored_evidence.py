# ruff: noqa: E501 (long plain-English test text)
"""V2-M01-T03 S2: the 15:45 scan records "not scored, and why" for each stock it did not score, and its score recipe
carries the scored bar and whether it was final.

Additive and forward-only: ledger rows (existing table, existing columns) for the scanned session only, written AFTER
all trading work, never raising into the scan, never changing a score, signal, order or position. No backfill.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func, select

from brain_m18_fixtures import v1_strategy
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.identity import ScoreLedger, Security
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.trading import Order, Position, Signal
from swing_trade_ml.services import engine, scan_gaps, score_history
from swing_trade_ml.services.identity import ledger, writer

SESSION = date(2026, 12, 15)  # a Tuesday
NOW = datetime(2026, 12, 15, 15, 46, tzinfo=IST)
_tokens = iter(range(974_000, 974_900))


def _model(db) -> MLModel:
    model = MLModel(
        name="swing_classifier", version="g2v1", algorithm="x", status=ModelStatus.ACTIVE,
        prediction_horizon_days=15,
    )  # fmt: skip
    db.add(model)
    db.flush()
    return model


def _stock(db, symbol: str, *, bars: int = 0, last: date = SESSION, identity: bool = True) -> Instrument:
    inst = Instrument(
        instrument_token=next(_tokens), tradingsymbol=symbol, exchange="NSE", instrument_type="EQ",
        is_active=True, is_watchlisted=True,
    )  # fmt: skip
    db.add(inst)
    db.flush()
    days: list[date] = []
    d = last
    while len(days) < bars:
        if d.weekday() < 5:
            days.append(d)
        d -= timedelta(days=1)
    for day in days:
        db.add(
            Candle(
                instrument_id=inst.id, interval="day",
                ts=datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC),
                open=100.0, high=101.0, low=99.0, close=100.0, volume=1000,
            )
        )  # fmt: skip
    db.flush()
    if identity:
        writer.ensure_for_instrument(db, inst)
    return inst


def _strategy(db, name="g2-ml", **kw):
    return v1_strategy(db, name=name, strategy_type="ml_swing", **kw)


def _gap_rows(db, symbol_inst: Instrument):
    sid = writer.ensure_for_instrument(db, symbol_inst)
    return list(
        db.scalars(
            select(ScoreLedger)
            .where(ScoreLedger.security_id == sid, ScoreLedger.source == "v1_scan")
            .order_by(ScoreLedger.id)
        )
    )


def _scored(db, inst: Instrument, model: MLModel, score=0.7):
    sid = writer.ensure_for_instrument(db, inst)
    ledger.append_score(
        db, security_id=sid, session_date=SESSION, source="v1_scan", score=score, horizon_days=15,
        model_name=model.name, model_version=model.version, model_id=model.id, scan_key=f"v1:{SESSION}",
    )  # fmt: skip


def _record(db):
    return scan_gaps.record_unscored(db, SESSION, NOW)


# ------------------------------------------------------------------------------------------ the gap rows


def test_a_stock_with_an_old_bar_gets_a_stale_row_with_the_date_and_the_models_line(db_session):
    model = _model(db_session)
    _strategy(db_session)
    inst = _stock(db_session, "G2STALE", bars=300, last=SESSION - timedelta(days=1))
    report = _record(db_session)
    (row,) = _gap_rows(db_session, inst)
    assert row.status == "stale" and row.score is None and row.session_date == SESSION
    assert (
        "not scored" in row.note.lower()
        and str(SESSION - timedelta(days=1)) in row.note
        and str(SESSION) in row.note
    )
    assert (row.model_name, row.model_version, row.horizon_days) == (model.name, model.version, 15)
    assert row.scan_key == f"v1:{SESSION}"
    assert report["written"] >= 1 and report["reasons"]["stale_bar"] >= 1


def test_a_stock_with_no_prices_gets_a_missing_row(db_session):
    _model(db_session)
    _strategy(db_session)
    inst = _stock(db_session, "G2NOPRICE", bars=0)
    _record(db_session)
    (row,) = _gap_rows(db_session, inst)
    assert row.status == "missing" and "no price history" in row.note.lower()


def test_a_current_stock_with_too_little_history_says_so(db_session):
    _model(db_session)
    _strategy(db_session)
    inst = _stock(db_session, "G2SHORT", bars=40)
    _record(db_session)
    (row,) = _gap_rows(db_session, inst)
    assert row.status == "no_score" and "40" in row.note and "260" in row.note


def test_a_current_stock_with_enough_history_but_no_score_gets_the_plain_no_score_row(db_session):
    _model(db_session)
    _strategy(db_session)
    inst = _stock(db_session, "G2NOSCORE", bars=300)
    _record(db_session)
    (row,) = _gap_rows(db_session, inst)
    assert row.status == "no_score" and "no score" in row.note.lower()


def test_a_stock_that_was_scored_gets_no_gap_row(db_session):
    model = _model(db_session)
    _strategy(db_session)
    inst = _stock(db_session, "G2OK", bars=300)
    _scored(db_session, inst, model)
    _record(db_session)
    rows = _gap_rows(db_session, inst)
    assert [r.status for r in rows] == ["scored"]


def test_running_it_twice_adds_nothing(db_session):
    _model(db_session)
    _strategy(db_session)
    inst = _stock(db_session, "G2TWICE", bars=300, last=SESSION - timedelta(days=2))
    _record(db_session)
    again = _record(db_session)
    assert len(_gap_rows(db_session, inst)) == 1 and again["written"] == 0


def test_a_later_score_for_the_same_session_becomes_the_next_revision_not_an_overwrite(db_session):
    model = _model(db_session)
    _strategy(db_session)
    inst = _stock(db_session, "G2LATER", bars=300)
    _record(db_session)
    _scored(db_session, inst, model, 0.66)
    rows = _gap_rows(db_session, inst)
    assert [(r.status, r.revision) for r in rows] == [("no_score", 1), ("scored", 2)]
    assert rows[1].supersedes_id == rows[0].id


def test_only_the_scanned_session_is_written_and_only_the_strategys_own_universe(db_session):
    _model(db_session)
    _strategy(db_session, name="g2-own-list").symbols = ["G2OWN"]
    own = _stock(db_session, "G2OWN", bars=300, last=SESSION - timedelta(days=2))
    other = _stock(db_session, "G2OTHER", bars=300, last=SESSION - timedelta(days=2))
    _record(db_session)
    assert len(_gap_rows(db_session, own)) == 1
    assert _gap_rows(db_session, other) == []  # not in this strategy's list
    assert {r.session_date for r in _gap_rows(db_session, own)} == {SESSION}  # no other session, no backfill


def test_a_stock_with_no_identity_is_counted_and_never_given_one(db_session):
    _model(db_session)
    _strategy(db_session)
    _stock(db_session, "G2NOID", bars=300, last=SESSION - timedelta(days=2), identity=False)
    before = db_session.scalar(select(func.count()).select_from(Security))
    report = _record(db_session)
    assert report["no_identity"] >= 1
    assert db_session.scalar(select(func.count()).select_from(Security)) == before


def test_without_an_active_model_nothing_is_written(db_session):
    _strategy(db_session)
    inst = _stock(db_session, "G2NOMODEL", bars=300, last=SESSION - timedelta(days=2))
    report = _record(db_session)
    assert report["written"] == 0 and _gap_rows(db_session, inst) == []


def test_it_scans_the_same_strategies_as_the_scan_does(db_session, monkeypatch):
    active = _strategy(db_session, name="g2-active")
    _strategy(db_session, name="g2-paused").is_active = False
    v1_strategy(db_session, name="g2-brain", strategy_type="brain", execution_mode="advisory")
    seen: list[str] = []
    monkeypatch.setattr(
        engine,
        "run_strategy",
        lambda db, strategy, interval="day": (
            seen.append(strategy.name) or engine.ScanResult(strategies_run=1)
        ),
    )
    engine.run_all_active(db_session)
    ours = [s.name for s in scan_gaps.scanned_strategies(db_session)]
    assert sorted(seen) == sorted(ours) and active.name in ours


# ------------------------------------------------------------------------------------------ it changes nothing else


def test_it_changes_no_score_signal_order_or_position(db_session):
    model = _model(db_session)
    _strategy(db_session)
    ok = _stock(db_session, "G2KEEP", bars=300)
    _scored(db_session, ok, model, 0.81)
    _stock(db_session, "G2GAP", bars=300, last=SESSION - timedelta(days=2))
    counts = lambda: tuple(  # noqa: E731
        db_session.scalar(select(func.count()).select_from(m)) for m in (Signal, Order, Position)
    )
    before = counts()
    _record(db_session)
    assert counts() == before
    (kept,) = _gap_rows(db_session, ok)
    assert kept.score == 0.81 and kept.status == "scored"


def test_it_never_raises_and_leaves_the_session_usable(db_session, monkeypatch):
    _model(db_session)
    _strategy(db_session)
    _stock(db_session, "G2BOOM", bars=300, last=SESSION - timedelta(days=2))

    def boom(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(ledger, "append_missing", boom)
    report = scan_gaps.record_unscored_safely(db_session, SESSION, NOW)
    assert report["ok"] is False and "secret detail" not in str(report)
    assert db_session.execute(select(1)).scalar() == 1


def test_the_scan_job_runs_it_after_the_strategies_and_never_lets_it_stop_the_scan(db_session, monkeypatch):
    from swing_trade_ml.services.scan_readiness import Readiness
    from swing_trade_ml.workers import heartbeat, jobs

    order: list[str] = []
    monkeypatch.setattr(
        engine,
        "run_all_active",
        lambda db, interval="day": order.append("scan") or engine.ScanResult(strategies_run=1),
    )
    monkeypatch.setattr(jobs.held_read, "score_tester_positions", lambda db: None)
    monkeypatch.setattr(jobs.held_read, "score_tracked_stocks", lambda db: None)
    monkeypatch.setattr(heartbeat, "write_last_scan", lambda data: order.append("record"))

    def spy(db, session, now=None):
        order.append("gaps")
        raise RuntimeError("must not stop the scan")

    monkeypatch.setattr(scan_gaps, "record_unscored_safely", spy)
    readiness = Readiness(target_session=SESSION, status="complete", required=1, arrived=1)
    result = jobs._scan_session(
        db_session, readiness, {"trigger": "scheduled", "attempts": 1, "followups": {}}
    )
    assert result.strategies_run == 1
    assert order.index("scan") < order.index("record")


# ------------------------------------------------------------------------------------------ recipe metadata


def _recipe_row(db, inst):
    (row,) = [r for r in _gap_rows(db, inst) if r.status == "scored"]
    return row


def test_a_scan_score_records_the_scored_bar_and_that_it_was_final(db_session, monkeypatch):
    inst = _stock(db_session, "G2RECIPE", bars=3)
    score_history.record_stock_scores(
        db_session, [(inst.id, 0.6, "swing_classifier:g2v1")], 0.4, today=SESSION
    )
    row = _recipe_row(db_session, inst)
    assert row.recipe["scored_bar_ts"] == datetime(2026, 12, 15, 0, 0, tzinfo=IST).isoformat()
    assert row.recipe["bar_final"] is True  # SESSION is long past 15:40 IST


def test_a_score_written_before_the_bar_is_final_says_so(db_session, monkeypatch):
    inst = _stock(db_session, "G2EARLY", bars=3, last=date.today())

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            fixed = datetime.combine(date.today(), time(15, 35), tzinfo=IST)
            return fixed.astimezone(tz) if tz else fixed

    monkeypatch.setattr(score_history, "datetime", Clock)
    score_history.record_stock_scores(
        db_session, [(inst.id, 0.6, "swing_classifier:g2v1")], 0.4, today=date.today()
    )
    assert _recipe_row(db_session, inst).recipe["bar_final"] is False


def test_the_new_recipe_fields_do_not_change_the_recipe_identity_or_the_score(db_session):
    model = _model(db_session)
    inst = _stock(db_session, "G2ID", bars=3)
    score_history.record_stock_scores(
        db_session, [(inst.id, 0.123456789, f"{model.name}:{model.version}")], 0.4, today=SESSION
    )
    row = _recipe_row(db_session, inst)
    plain = ledger.path_a_recipe(model, model.name, model.version)
    assert row.recipe_id == plain["recipe_id"] and row.score == 0.123456789
    assert (
        plain["scored_bar_ts"] is None and plain["bar_final"] is None
    )  # the writer, not the recipe, fills them


def test_a_failure_building_the_recipe_extras_never_drops_the_score_row(db_session, monkeypatch):
    inst = _stock(db_session, "G2FALLBACK", bars=3)
    real = ledger.path_a_recipe
    calls = []

    def flaky(model, name, version, **extras):
        calls.append(bool(extras))
        if extras:
            raise RuntimeError("extras broke")
        return real(model, name, version)

    monkeypatch.setattr(ledger, "path_a_recipe", flaky)
    score_history.record_stock_scores(
        db_session, [(inst.id, 0.6, "swing_classifier:g2v1")], 0.4, today=SESSION
    )
    row = _recipe_row(db_session, inst)
    assert row.score == 0.6 and row.recipe["scored_bar_ts"] is None  # the old plain recipe, the row is kept
    assert calls == [True, False]
