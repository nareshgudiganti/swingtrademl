# ruff: noqa: E501 (long lines in test code)
"""S4 (#390): the one stock intelligence read contract (services/stock_intelligence.py, docs/architecture/STOCK-INTELLIGENCE-READ.md).

Synthetic stocks only (FICTO4*). Three daily scans x three horizons are written through the real writers of the
horizon records and the score ledger, one Brain run adds per-horizon assessments, then the read service and the two
API routes are checked against direct queries. Every read is checked to write nothing.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import count

import pytest
from sqlalchemy import event, func, select

from identity_fixtures import instrument
from swing_trade_ml.brain.horizons.workflow import HorizonRecord
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.base import Base
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import horizon_records as hr
from swing_trade_ml.services import research_lifecycle as rl
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import ledger, writer

D1, D2, D3 = date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18)  # Mon, Tue, Wed
SESSIONS, HORIZONS = (D1, D2, D3), (5, 10, 15)
NOW = datetime(2026, 11, 18, 17, 0, tzinfo=IST)  # after the close of D3: D3 is the last closed session
_tok = count(390_900)
_n = count(1)


def _models(db):
    out = {}
    for h in HORIZONS:
        m = MLModel(
            name=f"s4_model_{h}",
            version=f"v{h}",
            algorithm="lightgbm",
            status=ModelStatus.ACTIVE,
            artifact_path="/nowhere/model.joblib",
            activated_at=NOW,
            label_kind="barrier",
            prediction_horizon_days=h,
            target_return_pct=0.08,
            stop_return_pct=0.04,
            feature_names=["rsi_14"],
            metrics={},
        )
        db.add(m)
        db.flush()
        out[h] = m
    return out


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _bar(db, inst, day, close=100.5):
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC),
            open=100.0,
            high=101.0,
            low=99.0,
            close=close,
            volume=1000,
        )
    )


def _record(symbol, horizon, session, score):
    return HorizonRecord(
        decision_horizon=horizon,
        symbol=symbol,
        input_session=session,
        evaluation_due_session=None,
        decision="TRADE",
        reason="s4 test",
        model_name=f"s4_model_{horizon}",
        model_version=f"v{horizon}",
        score=score,
        input_close=100.0,
        policy_code="p",
        target_pct=0.08,
        stop_pct=0.04,
    )


def _ficto(db, models, *, sessions=SESSIONS, horizons=HORIZONS, bars=True):
    """One stock with a record and a ledger row per session x horizon (the scan's own writers' shapes)."""
    inst = instrument(db, f"FICTO4{next(_n)}", token=next(_tok))
    sid = writer.ensure_for_instrument(db, inst)
    if bars:
        for d in SESSIONS:
            _bar(db, inst, d)
    for i, d in enumerate(sessions):
        for h in horizons:
            score = 0.5 + 0.01 * i + 0.001 * h
            hr.save_record(
                db,
                _record(inst.tradingsymbol, h, d, score),
                security_id=sid,
                model_id=models[h].id,
                scan_key=f"h{h}:{d}",
            )
            ledger.append_score(
                db,
                security_id=sid,
                session_date=d,
                source="v1_scan",
                score=score,
                horizon_days=h,
                model_name=f"s4_model_{h}",
                model_version=f"v{h}",
                scan_key=f"h{h}:{d}",
            )
    db.flush()
    return inst, sid


def _brain(db, inst, horizon=5, score=0.77):
    as_of = datetime(D3.year, D3.month, D3.day, 16, 0, tzinfo=IST)
    run_id = f"s4-run-{inst.id}"
    db.add(
        BrainRun(
            id=run_id, kind="nightly", as_of=as_of, book="paper", live=True, started_at=as_of, status="done"
        )
    )
    db.flush()
    dec = BrainHorizonDecision(
        run_id=run_id,
        symbol=inst.tradingsymbol,
        horizon_days=horizon,
        prediction_id=f"{run_id}:idea:{inst.tradingsymbol}:{horizon}d",
        state="decided",
        state_reason="x",
        word="WATCH",
        score=score,
        policy_code="p",
        target_pct=0.08,
        stop_pct=0.04,
    )
    db.add(dec)
    db.flush()
    return dec


def _counts(db) -> dict[str, int]:
    return {
        t.name: db.execute(select(func.count()).select_from(t)).scalar_one()
        for t in Base.metadata.sorted_tables
    }


# ------------------------------------------------------------------------------------------------- detail


def test_detail_matches_the_direct_reads_for_each_horizon(db_session, models):
    inst, sid = _ficto(db_session, models)
    dec = _brain(db_session, inst, 5)
    got = si.detail(db_session, sid, now=NOW, include_research=True)
    assert got["identity"]["security_id"] == sid and got["identity"]["symbol"] == inst.tradingsymbol
    assert got["context"]["state"] == "fresh" and got["context"]["latest_bar_date"] == D3
    lives = {r.record_id: r for r in rl.lifecycles_for(db_session, sid, D3)}
    for h in HORIZONS:
        block = got["horizons"][str(h)]
        direct = hr.records_for(db_session, sid, view="latest", horizon_days=h)
        assert {i["provenance"]["id"] for i in block["record_history"]} == {r.id for r in direct}
        newest = max(direct, key=lambda r: r.session_date)
        assert block["latest"]["provenance"]["id"] == newest.id and block["latest"]["session_date"] == D3
        assert (
            block["latest"]["score"] == newest.score and block["latest"]["model"]["name"] == f"s4_model_{h}"
        )
        assert block["latest"]["lifecycle"]["state"] == lives[newest.id].state
        assert block["research_only"] == (h != 5) == block["latest"]["research_only"]
        direct_ledger = ledger.history(db_session, sid, view="latest", horizon_days=h)
        assert [i["provenance"]["id"] for i in reversed(block["score_history"])] == [
            r.id for r in direct_ledger
        ]
        assert all(i["ledger_source"] == "v1_scan" and i["horizon_days"] == h for i in block["score_history"])
    brain = got["horizons"]["5"]["brain_history"]
    assert (
        [b["provenance"]["id"] for b in brain] == [dec.id]
        and brain[0]["score"] == 0.77
        and brain[0]["session_date"] == D3
    )
    assert got["horizons"]["10"]["brain_history"] == [] and got["horizons"]["10"]["brain_latest"] is None
    assert got["horizons"]["5"]["case_memory"]["count"] == 0
    assert got["limitations"]


def test_brain_assessment_without_a_score_stays_without_a_score(db_session, models):
    inst, sid = _ficto(db_session, models)
    dec = _brain(db_session, inst, 5)
    dec.score = None
    db_session.flush()
    got = si.detail(db_session, sid, now=NOW, include_research=True)
    assert got["horizons"]["5"]["brain_latest"]["score"] is None


def test_research_rows_are_stamped_and_everything_unvalidated_is_not_actionable(db_session, models):
    _, sid = _ficto(db_session, models)
    got = si.detail(db_session, sid, now=NOW, include_research=True)
    for h in HORIZONS:
        latest = got["horizons"][str(h)]["latest"]
        assert latest["actionable"] is False and latest["evidence_status"] in (
            "missing",
            "unvalidated",
            "insufficient",
        )
        assert latest["research_only"] is (h != 5)
    assert (
        got["horizons"]["15"]["latest"]["evidence_status"] == "unvalidated"
    )  # only 15D has an evidence file
    assert got["horizons"]["5"]["latest"]["evidence_status"] == "missing"
    assert "Research only" in got["horizons"]["10"]["latest"]["label"]
    assert "Not validated" in got["horizons"]["5"]["latest"]["label"]


def test_a_member_sees_only_5d_without_brain_or_a_decision_word(db_session, models):
    inst, sid = _ficto(db_session, models)
    _brain(db_session, inst, 5)
    got = si.detail(db_session, sid, now=NOW, include_research=False)
    assert list(got["horizons"]) == ["5"] and got["audience"] == "member"
    block = got["horizons"]["5"]
    assert "brain_history" not in block and "brain_latest" not in block and "case_memory" not in block
    assert block["latest"]["decision"] is None and block["latest"]["decision_hidden"] is True
    assert block["latest"]["plan"] is None and block["latest"]["reason"] is None
    assert not any(i["research_only"] for i in block["record_history"])
    with pytest.raises(si.ResearchHiddenError):
        si.detail(db_session, sid, now=NOW, include_research=False, horizons=[10])
    with pytest.raises(si.ResearchHiddenError):
        si.collection(db_session, now=NOW, include_research=False, horizons=[15])


def test_a_horizon_never_borrows_another_horizons_record(db_session, models):
    _, sid = _ficto(db_session, models, horizons=(5,))
    got = si.detail(db_session, sid, now=NOW, include_research=True)
    assert got["horizons"]["5"]["status"] == "recorded"
    for h in ("10", "15"):
        assert got["horizons"][h]["status"] == "no_record" and got["horizons"][h]["latest"] is None
        assert got["horizons"][h]["record_history"] == [] and got["horizons"][h]["score_history"] == []
        assert "never used instead" in got["horizons"][h]["note"]


def test_a_brain_assessment_of_another_horizon_does_not_fill_this_one(db_session, models):
    inst, sid = _ficto(db_session, models)
    _brain(db_session, inst, 15)
    got = si.detail(db_session, sid, now=NOW, include_research=True)
    assert got["horizons"]["5"]["brain_latest"] is None and got["horizons"]["15"]["brain_latest"] is not None


def test_missing_and_stale_data_are_explicit(db_session, models):
    inst, sid = _ficto(db_session, models, bars=False)
    got = si.detail(db_session, sid, now=NOW, include_research=True)
    assert got["context"]["state"] == "no_prices" and got["context"]["latest_close"] is None
    _bar(db_session, inst, D1)
    db_session.flush()
    stale = si.detail(db_session, sid, now=NOW, include_research=True)["context"]
    assert (
        stale["state"] == "stale" and stale["latest_bar_date"] == D1 and stale["latest_closed_session"] == D3
    )
    # a stock with nothing recorded at all
    bare = instrument(db_session, f"FICTO4{next(_n)}", token=next(_tok))
    bare_sid = writer.ensure_for_instrument(db_session, bare)
    got = si.detail(db_session, bare_sid, now=NOW, include_research=True)
    assert all(b["status"] == "no_record" for b in got["horizons"].values())
    assert si.detail(db_session, 987_654_321, now=NOW) is None


def test_old_record_is_flagged_as_not_the_latest_session(db_session, models):
    _, sid = _ficto(db_session, models, sessions=(D1,))
    block = si.detail(db_session, sid, now=NOW, include_research=True)["horizons"]["5"]
    assert block["latest"]["session_date"] == D1 and block["latest_is_latest_session"] is False


def test_history_is_bounded(db_session, models):
    _, sid = _ficto(db_session, models)
    one = si.detail(db_session, sid, now=NOW, include_research=True, days=1)
    assert one["window"]["since"] == one["window"]["until"] == D3
    assert [i["session_date"] for i in one["horizons"]["5"]["record_history"]] == [D3]
    assert one["horizons"]["5"]["latest"]["session_date"] == D3
    two = si.detail(db_session, sid, now=NOW, include_research=True, since=D2, until=D3)
    assert [i["session_date"] for i in two["horizons"]["5"]["score_history"]] == [D3, D2]  # newest first
    capped = si.detail(db_session, sid, now=NOW, include_research=True, limit=1)
    assert (
        len(capped["horizons"]["5"]["record_history"]) == 1 and capped["horizons"]["5"]["truncated"] is True
    )
    with pytest.raises(si.IntelligenceError):
        si.detail(db_session, sid, now=NOW, days=si.MAX_HISTORY_SESSIONS + 1)
    with pytest.raises(si.IntelligenceError):
        si.detail(db_session, sid, now=NOW, since=D3 - timedelta(days=400), until=D3)
    with pytest.raises(si.IntelligenceError):
        si.detail(db_session, sid, now=NOW, limit=si.MAX_LIST_ITEMS + 1)


# ---------------------------------------------------------------------------------------------- collection


def test_collection_returns_the_latest_per_horizon_and_pages(db_session, models):
    stocks = [_ficto(db_session, models)[1] for _ in range(5)]
    page1 = si.collection(db_session, now=NOW, include_research=True, limit=2)
    assert page1["total"] == 5 and len(page1["stocks"]) == 2 and page1["next_offset"] == 2
    page3 = si.collection(db_session, now=NOW, include_research=True, limit=2, offset=4)
    assert len(page3["stocks"]) == 1 and page3["next_offset"] is None
    seen = []
    for off in (0, 2, 4):
        seen += [
            s["identity"]["security_id"]
            for s in si.collection(db_session, now=NOW, include_research=True, limit=2, offset=off)["stocks"]
        ]
    assert seen == sorted(stocks)
    item = page1["stocks"][0]
    for h in HORIZONS:
        entry = item["horizons"][str(h)]
        assert entry["latest"]["session_date"] == D3 and entry["latest"]["horizon_days"] == h
        assert [s["ledger_source"] for s in entry["scores"]] == ["v1_scan"] and entry["scores"][0][
            "session_date"
        ] == D3
    # filters: one horizon, one session, one lifecycle state
    only5 = si.collection(db_session, now=NOW, include_research=True, horizons=[5])
    assert list(only5["stocks"][0]["horizons"]) == ["5"]
    d2 = si.collection(db_session, now=NOW, include_research=True, session=D2, horizons=[5])
    assert d2["total"] == 5 and d2["stocks"][0]["horizons"]["5"]["latest"]["session_date"] == D2
    assert (
        si.collection(db_session, now=NOW, include_research=True, session=D2 - timedelta(days=30))["total"]
        == 0
    )
    created = si.collection(db_session, now=NOW, include_research=True, state="created", horizons=[5])
    assert created["total"] == 5  # the newest records rest on the last closed session
    inflight = si.collection(
        db_session, now=NOW, include_research=True, state="in_progress", horizons=[5], session=D1
    )
    assert (
        inflight["total"] == 5
        and inflight["stocks"][0]["horizons"]["5"]["latest"]["lifecycle"]["state"] == "in_progress"
    )
    assert (
        si.collection(db_session, now=NOW, include_research=True, state="in_progress", horizons=[5])["total"]
        == 0
    )
    assert si.collection(db_session, now=NOW, include_research=True, state="completed")["total"] == 0
    with pytest.raises(si.IntelligenceError):
        si.collection(db_session, now=NOW, state="bogus")
    with pytest.raises(si.IntelligenceError):
        si.collection(db_session, now=NOW, limit=si.MAX_PAGE + 1)


def test_collection_for_a_member_has_no_research_rows(db_session, models):
    _ficto(db_session, models)
    got = si.collection(db_session, now=NOW, include_research=False)
    assert list(got["stocks"][0]["horizons"]) == ["5"] and got["audience"] == "member"
    assert "brain_latest" not in got["stocks"][0]["horizons"]["5"]
    assert got["stocks"][0]["horizons"]["5"]["latest"]["decision"] is None


class _Counter:
    def __init__(self, db):
        self.engine = db.get_bind()
        self.n = 0

    def _hit(self, *_a, **_k):
        self.n += 1

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._hit)
        return self

    def __exit__(self, *exc):
        event.remove(self.engine, "before_cursor_execute", self._hit)


@pytest.mark.parametrize("owner", [True, False])
def test_collection_uses_a_constant_number_of_statements(db_session, models, owner):
    inst, _ = _ficto(db_session, models)
    _brain(db_session, inst, 5)
    with _Counter(db_session) as one:
        got_one = si.collection(db_session, now=NOW, include_research=owner, limit=200)
    assert got_one["total"] == 1 and one.n > 0
    for _ in range(29):
        other, _sid = _ficto(db_session, models)
        _brain(db_session, other, 5)
    with _Counter(db_session) as many:
        got_many = si.collection(db_session, now=NOW, include_research=owner, limit=200)
    assert got_many["total"] == 30 and len(got_many["stocks"]) == 30
    assert many.n == one.n, f"statements grew with the number of stocks: {one.n} -> {many.n}"
    # the state filter and a session filter stay constant as well
    with _Counter(db_session) as filtered:
        si.collection(db_session, now=NOW, include_research=owner, limit=200, state="in_progress", session=D3)
    assert filtered.n <= one.n + 1


def test_reads_write_nothing(db_session, models):
    inst, sid = _ficto(db_session, models)
    _brain(db_session, inst, 5)
    before = _counts(db_session)
    si.detail(db_session, sid, now=NOW, include_research=True)
    si.detail(db_session, sid, now=NOW, include_research=False)
    si.collection(db_session, now=NOW, include_research=True)
    si.collection(db_session, now=NOW, include_research=False, state="in_progress")
    assert not db_session.new and not db_session.dirty and not db_session.deleted
    assert _counts(db_session) == before


# ------------------------------------------------------------------------------------------------- the API


def _as(db, username, role) -> dict[str, str]:
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="free")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.fixture()
def route_clock(monkeypatch):
    """The routes read the real clock (`datetime.now(UTC)`) while the fixtures are dated D1..D3 (Nov 2026).
    The profile's "latest" brain line only looks back RECENT_DAYS (30) calendar days from the last closed session, so
    the route test went red on 21 Dec 2026 once that session moved past D3 + 30 days. Give the two read functions the
    fixtures' own NOW, so the test no longer depends on the day it runs. Nothing else in the app is touched."""
    real_detail, real_collection = si.detail, si.collection

    def detail(db, security_id, *, now, **kw):
        return real_detail(db, security_id, now=NOW, **kw)

    def collection(db, *, now, **kw):
        return real_collection(db, now=NOW, **kw)

    monkeypatch.setattr(si, "detail", detail)
    monkeypatch.setattr(si, "collection", collection)


def test_the_routes_refuse_everyone_but_the_owner_and_serve_the_owner(client, db_session, models, route_clock):
    inst, sid = _ficto(db_session, models)
    _brain(db_session, inst, 5)
    owner = _as(db_session, "s4-owner", "owner")
    for path in ("/api/v1/ml/stock-intelligence", f"/api/v1/ml/stock-intelligence/{sid}"):
        assert client.get(path).status_code == 401  # no credentials
        assert client.get(path, headers=_as(db_session, f"s4-m-{path[-3:]}", "member")).status_code == 403
        assert client.get(path, headers=_as(db_session, f"s4-t-{path[-3:]}", "tester")).status_code in (
            200,
            403,
        )
    detail = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=owner)
    assert detail.status_code == 200 and detail.json()["horizons"]["10"]["latest"]["research_only"] is True
    assert detail.json()["context"]["latest_closed_session"] == D3.isoformat()  # the frozen clock is the one in use
    assert detail.json()["horizons"]["5"]["brain_latest"]["score"] == 0.77
    listing = client.get("/api/v1/ml/stock-intelligence?horizon=5&horizon=15&limit=10", headers=owner)
    assert listing.status_code == 200 and listing.json()["total"] == 1
    assert client.get("/api/v1/ml/stock-intelligence/987654321", headers=owner).status_code == 404
    assert client.get("/api/v1/ml/stock-intelligence?limit=201", headers=owner).status_code == 422
    assert client.get(f"/api/v1/ml/stock-intelligence/{sid}?days=121", headers=owner).status_code == 422
    assert client.get("/api/v1/ml/stock-intelligence?horizon=7", headers=owner).status_code == 422


def test_a_tester_reaching_the_route_never_gets_research_rows(client, db_session, models):
    """If a plan rule ever opens the route, the service still hides research rows from anyone who is not the owner."""
    _, sid = _ficto(db_session, models)
    tester = _as(db_session, "s4-tester", "tester")
    r = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=tester)
    if r.status_code == 200:
        assert list(r.json()["horizons"]) == ["5"]


def test_resolve_route_maps_a_symbol_to_the_permanent_id_and_refuses_unknown(db_session):
    """#390 S6 prep: screens hold a symbol; the shared read is keyed by the permanent id."""
    from datetime import datetime

    from fastapi import HTTPException

    from swing_trade_ml.api.v1.endpoints import ml as ml_routes
    from swing_trade_ml.core.market_session import IST
    from swing_trade_ml.db.models.market import Instrument
    from swing_trade_ml.services.identity import resolve, writer

    inst = Instrument(
        instrument_token=990_777, tradingsymbol="FICTOR", exchange="NSE", instrument_type="EQ", is_active=True
    )
    db_session.add(inst)
    db_session.flush()
    sid = writer.ensure_for_instrument(db_session, inst)
    assert resolve(db_session, symbol="FICTOR", on_date=datetime.now(IST).date()) == sid

    class _P:
        is_owner = False

    assert ml_routes.stock_intelligence_resolve("fictor", db_session, _P()) == {
        "symbol": "FICTOR",
        "security_id": sid,
    }
    try:
        ml_routes.stock_intelligence_resolve("NOSUCHSTOCK", db_session, _P())
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("an unknown symbol must be refused")


def test_collection_by_symbols_returns_exactly_those_stocks_in_constant_statements(db_session, models):
    """#390 S6: Portfolio, Groww Tracker and Daily Scan ask for their own stocks: one call, no paging guess."""
    a, sid_a = _ficto(db_session, models)
    b, sid_b = _ficto(db_session, models, horizons=(5,))
    for _ in range(3):
        _ficto(db_session, models)  # other stocks with records: never returned when symbols are given
    got = si.collection(
        db_session,
        now=NOW,
        include_research=True,
        symbols=[a.tradingsymbol.lower(), b.tradingsymbol, "NOSUCH"],
    )
    assert [s["identity"]["security_id"] for s in got["stocks"]] == sorted([sid_a, sid_b])
    assert got["unresolved_symbols"] == ["NOSUCH"] and got["universe_capped"] is False
    only_b = next(s for s in got["stocks"] if s["identity"]["security_id"] == sid_b)
    assert only_b["horizons"]["10"]["status"] == "no_record" and only_b["horizons"]["10"]["latest"] is None
    with _Counter(db_session) as two:
        si.collection(db_session, now=NOW, include_research=True, symbols=[a.tradingsymbol, b.tradingsymbol])
    more = [_ficto(db_session, models)[0].tradingsymbol for _ in range(10)]
    with _Counter(db_session) as twelve:
        si.collection(
            db_session, now=NOW, include_research=True, symbols=[a.tradingsymbol, b.tradingsymbol, *more]
        )
    assert twelve.n == two.n, f"statements grew with the number of symbols: {two.n} -> {twelve.n}"
    with pytest.raises(si.IntelligenceError):
        si.collection(db_session, now=NOW, symbols=[f"S{i}" for i in range(si.MAX_PAGE + 1)])


# ---------------------------------------------------------------- D16: member 5D data checks (plans with TradeMind)


def _plan_member(db, username, plan):
    user = User(username=username, hashed_password="x", is_active=True, role="member", plan=plan)
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


def test_d16_a_plan_without_trademind_still_gets_403(client, db_session, models):
    _, sid = _ficto(db_session, models)
    free = _plan_member(db_session, "d16-free", "free")
    assert client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=free).status_code == 403
    assert (
        client.get("/api/v1/ml/stock-intelligence", headers=free).status_code == 403
    )  # the list stays closed


def test_d16_a_trademind_member_sees_5d_checks_only_and_nothing_of_research(client, db_session, models):
    inst, sid = _ficto(db_session, models)
    _brain(db_session, inst, 5)
    pro = _plan_member(db_session, "d16-pro", "pro")
    r = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=pro)
    assert r.status_code == 200
    body = r.json()
    assert body["audience"] == "member" and list(body["horizons"]) == ["5"]
    assert "brain_latest" not in body["horizons"]["5"] and "case_memory" not in body["horizons"]["5"]
    assert not any("Brain" in x for x in body["limitations"])
    checks = body["data_checks"]
    assert checks["audience"] == "member"
    assert "details" not in str(checks)
    for c in (checks["data_quality"] or {}).get("components", []):
        assert set(c) == {"name", "score", "ok"}
    if checks["eligibility"] is not None:
        assert set(checks["eligibility"]) <= {"status", "reasons"}
        assert checks["eligibility"]["status"] in {"eligible", "not_eligible", "not_covered"}
    # a member asking for the research horizons is refused
    assert (
        client.get(f"/api/v1/ml/stock-intelligence/{sid}?horizon=10&horizon=15", headers=pro).status_code
        == 403
    )


def test_d16_not_followed_is_shown_to_a_member_as_not_covered():
    from swing_trade_ml.services.stock_data_checks import NOT_FOLLOWED_TEXT, member_view

    full = {
        "session": "2026-01-02",
        "data_quality": None,
        "eligibility": {"status": "not_followed", "reasons": [], "details": [NOT_FOLLOWED_TEXT]},
    }
    out = member_view(full)
    assert out["eligibility"] == {"status": "not_covered"}
    assert "scan" not in str(out).lower() and "watchlist" not in str(out).lower()


def test_d16_the_owner_still_gets_the_full_checks(client, db_session, models):
    _, sid = _ficto(db_session, models)
    owner = _as(db_session, "d16-owner", "owner")
    body = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=owner).json()
    assert body["audience"] == "owner" and "audience" not in body["data_checks"]
    assert set(body["horizons"]) == {"5", "10", "15"}


def _member_checks(quality, eligibility):
    from swing_trade_ml.services.stock_data_checks import member_view

    return member_view({"session": "2026-01-02", "data_quality": quality, "eligibility": eligibility})


_Q = {
    "symbol": "X",
    "as_of": "a",
    "score": 0.9,
    "fresh": True,
    "last_bar_date": "2026-01-02",
    "components": [
        {"name": "freshness", "score": 1.0, "penalty": 0.0, "ok": True, "reason": "r", "details": ["raw"]}
    ],
}


def test_d16_state_failed_eligibility_gives_a_plain_reason_and_no_raw_details():
    out = _member_checks(
        _Q,
        {
            "status": "not_eligible",
            "reasons": [{"code": "event_window", "text": "Results are close."}],
            "details": ["raw gate sentence"],
        },
    )
    assert out["eligibility"] == {
        "status": "not_eligible",
        "reasons": [{"code": "event_window", "text": "Results are close."}],
    }
    assert "raw" not in str(out)


def test_d16_state_stale_keeps_the_stored_date_and_flag():
    out = _member_checks(
        {**_Q, "fresh": False, "last_bar_date": "2025-12-24"}, {"status": "eligible", "reasons": []}
    )
    assert out["data_quality"]["fresh"] is False and out["data_quality"]["last_bar_date"] == "2025-12-24"


def test_d16_state_unavailable_is_null_never_a_zero_score():
    out = _member_checks(None, None)
    assert out["data_quality"] is None and out["eligibility"] is None
    assert "score" not in str(out)


def test_d16_unreadable_part_comes_through_as_null_not_zero(db_session):
    from datetime import date

    from swing_trade_ml.services.stock_data_checks import checks_for, member_view

    out = member_view(checks_for(db_session, None, date(2026, 1, 2)))
    assert out["data_quality"] is None and out["eligibility"] is None


# ------------------------------------------------------------ D24: lookup for plan members, and the profile's states


def test_d24_resolve_is_open_to_a_trademind_member_and_closed_to_other_plans(client, db_session, models):
    inst, sid = _ficto(db_session, models)
    pro = _plant_member(db_session, "d24-pro", "pro")
    free = _plant_member(db_session, "d24-free", "free")
    owner = _as(db_session, "d24-owner", "owner")
    path = f"/api/v1/ml/stock-intelligence/resolve/{inst.tradingsymbol}"
    got = client.get(path, headers=pro)
    assert got.status_code == 200 and got.json() == {"symbol": inst.tradingsymbol, "security_id": sid}
    assert client.get(path, headers=owner).json() == got.json()  # the same answer the owner gets
    assert client.get(path, headers=free).status_code == 403
    # an unknown symbol behaves as for the owner: 404, for both
    unknown = "/api/v1/ml/stock-intelligence/resolve/NOSUCHFX9"
    assert client.get(unknown, headers=owner).status_code == 404
    assert client.get(unknown, headers=pro).status_code == 404
    assert client.get(unknown, headers=free).status_code == 403


def test_d24_a_member_profile_does_not_need_any_brain_run(client, db_session, models):
    from swing_trade_ml.db.models.brain import BrainRun

    _, sid = _ficto(db_session, models)
    assert db_session.query(BrainRun).count() == 0
    pro = _plant_member(db_session, "d24-nobrain", "pro")
    r = client.get(f"/api/v1/ml/stock-intelligence/{sid}", headers=pro)
    assert r.status_code == 200 and r.json()["audience"] == "member"
    assert r.json()["states"]["resolved"] == "yes"


def test_d24_state_score_available_and_unavailable(client, db_session, models):
    _, with_score = _ficto(db_session, models)
    _, no_five_day = _ficto(db_session, models, horizons=(10,))  # only a research horizon is recorded
    pro = _plant_member(db_session, "d24-score", "pro")
    assert (
        client.get(f"/api/v1/ml/stock-intelligence/{with_score}", headers=pro).json()["states"]["score"]
        == "available"
    )
    body = client.get(f"/api/v1/ml/stock-intelligence/{no_five_day}", headers=pro).json()
    assert body["states"]["score"] == "unavailable"
    assert body["horizons"]["5"]["latest"] is None  # nothing is filled in


def test_d24_state_prices_fresh_stale_and_missing():
    from swing_trade_ml.services.stock_intelligence import profile_states

    def out(state, score=0.6):
        return {"context": {"state": state}, "horizons": {"5": {"latest": {"score": score}}}}

    assert profile_states(out("fresh"))["freshness"] == "fresh"
    assert profile_states(out("stale"))["freshness"] == "stale"
    assert profile_states(out("no_prices"))["freshness"] == "no_prices"
    assert profile_states({})["freshness"] == "no_prices"  # never "fresh" by default


def test_d24_state_coverage_covered_not_covered_and_unknown():
    from swing_trade_ml.services.stock_data_checks import member_view
    from swing_trade_ml.services.stock_intelligence import profile_states

    def covered(status):
        checks = member_view(
            {
                "session": "2026-01-02",
                "data_quality": None,
                "eligibility": {"status": status, "reasons": [], "details": []},
            }
        )
        return profile_states({"data_checks": checks})["coverage"]

    assert covered("eligible") == "covered"
    assert covered("not_eligible") == "covered"  # followed, but a rule fails: still covered
    assert covered("not_followed") == "not_covered"  # same word the member sees (#876)
    assert profile_states({})["coverage"] == "unknown"  # no check served: nothing is guessed


def _plant_member(db, username, plan):
    return _plan_member(db, username, plan)
