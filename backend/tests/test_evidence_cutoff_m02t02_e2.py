# ruff: noqa: E501 (plain-English test text)
"""V2-M02-T02 slice E2: an optional "as known at" time on the existing stock-intelligence detail and its route.

`GET /ml/stock-intelligence/{security_id}?as_known_at=<time with zone>[&book=paper|live]` shows the stock as the system
held it at that time. No new route. The default (no parameter) is the response of today. Under a cutoff:

* records, score rows and Brain assessments written after it are absent; a run that had not finished is not known;
* the Brain book is always passed (default "paper"); a "live" book needs the same right the Brain routes ask for;
* anything computed today (the evidence status from today's model registry, the case-memory count, the newest bar's
  close, the market-mode run) is bounded to the cutoff, or left out and labelled, never shown as historical.

Fictional data. Role rules are exactly the route's today (owner / plan with "trademind" / others refused).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import update

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainHorizonDecision, BrainRun
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.services import stock_intelligence as si
from test_s4_stock_intelligence import D1, D2, D3, _as, _ficto, _models, _plan_member

CUT = datetime(2026, 11, 17, 22, 0, tzinfo=IST)  # D2 (Tue), after the close; D3 not yet scanned
EARLY = datetime(2026, 11, 17, 20, 0, tzinfo=IST)
LATE = datetime(2026, 11, 18, 20, 0, tzinfo=IST)
TODAY = datetime(2026, 11, 18, 22, 0, tzinfo=IST)  # D3 (Wed), after the last seeded run finished
URL = "/api/v1/ml/stock-intelligence/{}"


@pytest.fixture()
def models(db_session):
    return _models(db_session)


def _stamp_written(db, sid):
    """D1 and D2 rows were written by the cutoff, D3 rows the day after (test schema only)."""
    for model in (HorizonRecordRow, ScoreLedger):
        for session, when in ((D1, EARLY), (D2, EARLY), (D3, LATE)):
            db.execute(
                update(model)
                .where(model.security_id == sid, model.session_date == session)
                .values(scored_at=when)
            )
    db.expire_all()


def _run(db, run_id, finished, *, book="paper", kind="nightly", status="done", day=D2):
    as_of = datetime(day.year, day.month, day.day, 16, tzinfo=UTC)  # 21:30 IST
    db.add(BrainRun(id=run_id, kind=kind, as_of=as_of, book=book, live=True, started_at=as_of - timedelta(hours=1), finished_at=finished, status=status))  # fmt: skip
    db.flush()
    return run_id


def _decide(db, run_id, symbol, horizon=5, score=0.7):
    db.add(BrainHorizonDecision(run_id=run_id, symbol=symbol, horizon_days=horizon, prediction_id=f"{run_id}:{symbol}:{horizon}", state="decided", state_reason="x", word="WATCH", score=score, policy_code="p", target_pct=0.08, stop_pct=0.04))  # fmt: skip
    db.flush()


def _seed(db, models):
    inst, sid = _ficto(db, models)
    _stamp_written(db, sid)
    sym = inst.tradingsymbol
    for run_id, finished, extra in (
        ("e2-known", datetime(2026, 11, 17, 21, 45, tzinfo=IST), {}),
        ("e2-late", datetime(2026, 11, 18, 21, 45, tzinfo=IST), {}),  # finished after the cutoff
        ("e2-live", datetime(2026, 11, 17, 21, 45, tzinfo=IST), {"book": "live"}),  # another book
        ("e2-why", datetime(2026, 11, 17, 21, 50, tzinfo=IST), {"kind": "why"}),  # not a nightly run
    ):
        _run(db, run_id, finished, **extra)
        _decide(db, run_id, sym, score=0.7)
    return inst, sid


def _get(client, sid, headers, **params):
    return client.get(URL.format(sid), headers=headers, params=params)


def _owner(db):
    return _as(db, "e2-owner", "owner")


def _sessions(body, key="record_history", h="5"):
    return sorted(i["session_date"] for i in body["horizons"][h][key])


# --- point in time -------------------------------------------------------------------------------------------------
def test_rows_written_after_the_cutoff_are_absent_and_before_are_kept(client, db_session, models):
    _, sid = _seed(db_session, models)
    body = _get(client, sid, _owner(db_session), as_known_at=CUT.isoformat()).json()
    assert _sessions(body) == [D1.isoformat(), D2.isoformat()]  # D3 was written the next day
    assert _sessions(body, "score_history") == [D1.isoformat(), D2.isoformat()]
    assert body["horizons"]["5"]["latest"]["session_date"] == D2.isoformat()
    assert (
        body["context"]["latest_closed_session"] == D2.isoformat()
    )  # the session closed by then, not today's


def test_only_the_known_paper_nightly_run_is_shown(client, db_session, models):
    _, sid = _seed(db_session, models)
    body = _get(client, sid, _owner(db_session), as_known_at=CUT.isoformat()).json()
    runs = {i["provenance"]["run_id"] for i in body["horizons"]["5"]["brain_history"]}
    assert runs == {"e2-known"}  # not the run that finished later, not the live book, not the why run
    assert body["market_context"]["run_id"] == "e2-known"  # the market mode is the one known then


def test_the_default_is_exactly_today_and_carries_no_historical_marker(client, db_session, models, pin_now):
    """The default view looks back a fixed number of market sessions from now, so "now" is pinned to the fixtures' own
    last evening: with the real clock the test went red once the seeded November runs were older than that."""
    pin_now(si, TODAY, "detail")
    _, sid = _seed(db_session, models)
    owner = _owner(db_session)
    body = _get(client, sid, owner).json()
    assert "as_known_at" not in body
    assert body["horizons"]["5"]["latest"]["session_date"] != D1.isoformat()
    assert {i["provenance"]["run_id"] for i in body["horizons"]["5"]["brain_history"]} >= {"e2-late"}


# --- never present current evidence as historical -------------------------------------------------------------------
def test_current_evidence_is_labelled_not_shown_as_historical(client, db_session, models):
    _, sid = _seed(db_session, models)
    body = _get(client, sid, _owner(db_session), as_known_at=CUT.isoformat()).json()
    five = body["horizons"]["5"]
    latest = five["latest"]
    assert latest["evidence_status"] == "not_as_of" and latest["actionable"] is False
    assert latest["model"]["role"] is None  # the registry's role today, not then
    assert all(i["evidence_status"] == "not_as_of" for i in five["record_history"])
    assert five["case_memory"]["count"] is None and "not as of" in five["case_memory"]["note"]
    marker = body["as_known_at"]
    assert marker["known_at"].startswith("2026-11-17T22:00") and marker["book"] == "paper"
    assert marker["not_as_of"] and "current" in marker["note"]
    assert body["context"]["latest_bar_date"] <= D2.isoformat()  # no bar after the cutoff's session


# --- role and cross-account isolation --------------------------------------------------------------------------------
def test_anonymous_and_unplanned_members_are_refused_with_or_without_the_parameter(
    client, db_session, models
):
    _, sid = _seed(db_session, models)
    q = {"as_known_at": CUT.isoformat()}
    assert client.get(URL.format(sid), params=q).status_code == 401
    assert _get(client, sid, _plan_member(db_session, "e2-free", "free"), **q).status_code == 403


def test_a_trademind_member_gets_the_member_view_only_as_known_then(client, db_session, models):
    _, sid = _seed(db_session, models)
    pro = _plan_member(db_session, "e2-pro", "pro")
    r = _get(client, sid, pro, as_known_at=CUT.isoformat())
    assert r.status_code == 200
    body = r.json()
    assert body["audience"] == "member" and list(body["horizons"]) == ["5"]
    assert "brain_history" not in body["horizons"]["5"] and "brain_latest" not in body["horizons"]["5"]
    assert "case_memory" not in body["horizons"]["5"]
    assert "e2-live" not in str(body) and "e2-late" not in str(body)  # no other book, no later run (market mode is open to members today)
    assert _sessions(body) == [D1.isoformat(), D2.isoformat()]
    # research horizons stay refused under a cutoff too
    assert _get(client, sid, pro, as_known_at=CUT.isoformat(), horizon=[10, 15]).status_code == 403


def test_a_member_cannot_reach_the_live_book_through_the_cutoff(client, db_session, models):
    _, sid = _seed(db_session, models)
    pro = _plan_member(db_session, "e2-pro2", "pro")
    r = _get(client, sid, pro, as_known_at=CUT.isoformat(), book="live")
    assert r.status_code == 403
    assert "e2-live" not in r.text


def test_an_api_key_caller_cannot_read_the_live_book(client, db_session, models):
    _, sid = _seed(db_session, models)
    r = client.get(
        URL.format(sid),
        headers={"X-API-Key": "test-api-key"},
        params={"as_known_at": CUT.isoformat(), "book": "live"},
    )
    assert r.status_code == 403
    assert "e2-live" not in r.text


def test_market_mode_names_the_run_current_then_even_if_a_same_day_rerun_superseded_it(
    client, db_session, models
):
    """Review of #1167 (Major 2): e2-known finished 21:45, the rerun 23:00 superseded it after the 22:00 cutoff. Both
    the market mode and the Brain history must still name e2-known."""
    _, sid = _seed(db_session, models)
    rerun = _run(db_session, "e2-rerun", datetime(2026, 11, 17, 23, 0, tzinfo=IST))
    db_session.execute(update(BrainRun).where(BrainRun.id == "e2-known").values(status="superseded"))
    db_session.expire_all()
    ctx = {"data_manifest": {"universe_count": 50}}
    db_session.execute(update(BrainRun).where(BrainRun.id.in_(("e2-known", rerun))).values(context=ctx))
    body = _get(client, sid, _owner(db_session), as_known_at=CUT.isoformat()).json()
    assert body["market_context"]["run_id"] == "e2-known"
    runs = {i["provenance"]["run_id"] for i in body["horizons"]["5"]["brain_history"]}
    assert runs == {"e2-known"}  # one run, named by both blocks


def test_the_live_book_is_the_owners_real_account_right_only(client, db_session, models, monkeypatch):
    from swing_trade_ml.core.config import settings

    _, sid = _seed(db_session, models)
    owner = _owner(db_session)  # an owner not named in REAL_ACCOUNT_USERS may not read the live book
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "someone-else")
    assert _get(client, sid, owner, as_known_at=CUT.isoformat(), book="live").status_code == 403
    monkeypatch.setattr(settings, "REAL_ACCOUNT_USERS", "e2-owner")
    r = _get(client, sid, owner, as_known_at=CUT.isoformat(), book="live")
    assert r.status_code == 200
    assert {i["provenance"]["run_id"] for i in r.json()["horizons"]["5"]["brain_history"]} == {"e2-live"}
    paper = _get(
        client, sid, owner, as_known_at=CUT.isoformat()
    ).json()  # the default book never shows live rows
    assert "e2-live" not in str(paper)


def test_another_stocks_runs_and_the_live_book_never_appear_in_a_paper_view(client, db_session, models):
    """Two stocks (A seeded with paper and live decisions, B with none): the paper view of either shows only that
    stock's own paper rows, and no live-book row."""
    _, sid_a = _seed(db_session, models)
    _, sid_b = _ficto(db_session, models)
    _stamp_written(db_session, sid_b)
    owner = _owner(db_session)
    a = _get(client, sid_a, owner, as_known_at=CUT.isoformat()).json()
    b = _get(client, sid_b, owner, as_known_at=CUT.isoformat()).json()
    assert a["identity"]["security_id"] == sid_a and b["identity"]["security_id"] == sid_b
    assert b["horizons"]["5"]["brain_history"] == []  # stock B carries none of stock A's runs
    assert "e2-live" not in str(a) and "e2-live" not in str(b)


# --- parameter rules -----------------------------------------------------------------------------------------------------
def test_a_naive_future_or_garbled_time_is_refused(client, db_session, models):
    _, sid = _seed(db_session, models)
    owner = _owner(db_session)
    assert _get(client, sid, owner, as_known_at="2026-11-17T22:00:00").status_code == 422  # no zone
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert _get(client, sid, owner, as_known_at=future).status_code == 422
    assert _get(client, sid, owner, as_known_at="yesterday").status_code == 422
    assert _get(client, sid, owner, book="live").status_code == 422  # book means nothing without a cutoff


def test_the_service_refuses_a_naive_cutoff_and_the_default_has_no_marker(db_session, models):
    _, sid = _ficto(db_session, models)
    now = datetime(2026, 11, 18, 17, 0, tzinfo=IST)
    with pytest.raises(ValueError):
        si.detail(db_session, sid, now=now, known_by=datetime(2026, 11, 17, 22, 0))
    assert "as_known_at" not in si.detail(db_session, sid, now=now)
    assert date(2026, 11, 18) == D3
