# ruff: noqa: E501 (plain-English test text)
"""Member stock reads and collections show only member-visible score sources (Brain scores stay owner-only).

One rule in `services/stock_intelligence.py` covers both shapes: the one-stock read (`score_history`) and the
collection (`scores`). Fictional stocks, a fixed clock, both Brain books.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.identity import SOURCES
from swing_trade_ml.services import stock_intelligence as si
from swing_trade_ml.services.identity import ledger
from test_evidence_report import _stamp
from test_s4_stock_intelligence import D3, NOW, _as, _brain, _ficto, _models, _plan_member

STOCK = "/api/v1/ml/stock-intelligence"
MEMBER_SOURCES = {"v1_scan", "tracker", "catch_up", "backfill"}


@pytest.fixture()
def models(db_session):
    return _models(db_session)


@pytest.fixture()
def api(client, pin_now):
    pin_now(si, NOW, "detail", "collection")
    return client


@pytest.fixture()
def owner(db_session):
    return _as(db_session, "scores-owner", "owner")


@pytest.fixture()
def member(db_session):
    """A plan WITH TradeMind: the widest a non-owner gets."""
    return _plan_member(db_session, "scores-member", "pro")


def _get(api, url, headers, **params):
    r = api.get(url, headers=headers, params=params)
    assert r.status_code == 200, (url, r.status_code, r.text)
    return r.json()


def _world(db, models):
    """One stock with its stored records and one finished paper nightly Brain run, written by the real writer."""
    inst, sid = _ficto(db, models)
    hd = _brain(db, inst, 5, 0.77)
    db.add(
        BrainDecision(
            run_id=hd.run_id,
            symbol=inst.tradingsymbol,
            kind="idea",
            word="WATCH",
            confidence=0.77,
            reasons=[],
            prediction_horizon_days=5,
        )
    )
    db.flush()
    ledger.append_from_brain_run(db, hd.run_id)
    _stamp(db)
    return inst, sid


def _live_book_run(db, models):
    """A finished live-book nightly run that recorded a holding score."""
    inst, sid = _ficto(db, models)
    as_of = datetime(D3.year, D3.month, D3.day, 16, 0, tzinfo=NOW.tzinfo)
    run_id = f"x1-live-{inst.id}"
    db.add(
        BrainRun(
            id=run_id, kind="nightly", as_of=as_of, book="live", live=True, started_at=as_of, status="done"
        )
    )
    db.flush()
    db.add(
        BrainDecision(
            run_id=run_id,
            symbol=inst.tradingsymbol,
            kind="holding",
            word="HOLD",
            confidence=0.31,
            reasons=[],
            prediction_horizon_days=5,
        )
    )
    db.flush()
    ledger.append_from_brain_run(db, run_id)  # as brain/service.py does after a live nightly run
    _stamp(db)
    return inst, sid, run_id


def _sources(items) -> set:
    return {i["ledger_source"] for i in items}


def test_a_member_stock_read_carries_no_brain_ledger_row(api, db_session, models, member):
    _, sid = _world(db_session, models)
    body = _get(api, f"{STOCK}/{sid}", member)
    assert [i for i in body["horizons"]["5"]["score_history"] if i["ledger_source"] == "brain"] == []
    assert _sources(body["horizons"]["5"]["score_history"]) == {"v1_scan"}  # the rest is still there


def test_a_member_stock_read_keeps_to_member_visible_rows_after_a_live_book_run(
    api, db_session, models, member
):
    _, sid, run_id = _live_book_run(db_session, models)

    for params in ({}, {"as_known_at": NOW.isoformat()}):  # the second is the paper book by rule
        r = api.get(f"{STOCK}/{sid}", headers=member, params=params)
        assert r.status_code == 200
        for private in ("brain holding", ":live", run_id):
            assert private not in r.text, private


def test_the_context_comes_from_the_paper_book_for_a_member_and_for_the_owner(db_session, models):
    """Market mode and sector: a newer live-book run answers nobody here."""
    _, sid = _world(db_session, models)
    paper_run = si.detail(db_session, sid, now=NOW)["market_context"]["run_id"]
    assert paper_run.startswith("s4-run-")  # the paper run of `_world`
    later = datetime(D3.year, D3.month, D3.day, 17, 0, tzinfo=NOW.tzinfo)
    live = BrainRun(
        id="scores-live-later", kind="nightly", as_of=later, book="live", live=True, status="done"
    )
    live.started_at = live.finished_at = later
    db_session.add(live)
    db_session.flush()

    member_read = si.detail(db_session, sid, now=NOW)
    assert member_read["market_context"]["run_id"] == member_read["sector"]["run_id"] == paper_run
    assert live.id not in str(member_read)
    [listed] = si.collection(db_session, now=NOW, security_ids=[sid])["stocks"]
    assert listed["sector"]["run_id"] == paper_run

    owner_read = si.detail(db_session, sid, now=NOW, include_research=True)
    assert owner_read["market_context"]["run_id"] == paper_run  # V3-D-03: the same night on every screen
    [listed] = si.collection(db_session, now=NOW, include_research=True, security_ids=[sid])["stocks"]
    assert listed["sector"]["run_id"] == paper_run


def test_the_route_gives_a_member_the_daytime_warning_without_owner_text(api, db_session, models, member):
    _, sid = _world(db_session, models)
    typed = "Owner paused new buys: my broker is moving my account, ring Sam."
    later = datetime(D3.year, D3.month, D3.day, 17, 0, tzinfo=NOW.tzinfo)
    check = BrainRun(id="day-check", kind="intraday", as_of=later, book="paper", live=True, status="done")
    check.started_at = check.finished_at = later
    check.banner_mode, check.banner_headline = "NO_NEW_TRADES", typed
    db_session.add(check)
    db_session.flush()
    r = api.get(f"{STOCK}/{sid}", headers=member)
    warning = r.json()["market_context"]["stricter_daytime_check"]
    assert warning["run_id"] == "day-check" and warning["mode"] == "NO_NEW_TRADES"
    assert "Sam" not in r.text


def test_the_owner_still_sees_the_brain_rows(api, db_session, models, owner):
    _, sid, run_id = _live_book_run(db_session, models)

    for params in ({}, {"as_known_at": NOW.isoformat()}):
        history = _get(api, f"{STOCK}/{sid}", owner, **params)["horizons"]["5"]["score_history"]
        [row] = [i for i in history if i["ledger_source"] == "brain"]
        assert row["score"] == 0.31 and row["note"].startswith("brain holding")
        assert row["scan_key"].endswith(":live") and row["provenance"]["run_ref"] == run_id

    [stock] = _get(api, STOCK, owner, security_id=sid)["stocks"]
    assert _sources(stock["horizons"]["5"]["scores"]) == {"v1_scan", "brain"}


@pytest.mark.parametrize("named", [True, False])
def test_the_collection_for_a_non_owner_has_no_brain_score(db_session, models, named):
    _, sid, run_id = _live_book_run(db_session, models)
    asked = {"security_ids": [sid]} if named else {}

    [member_stock] = si.collection(db_session, now=NOW, **asked)["stocks"]
    assert _sources(member_stock["horizons"]["5"]["scores"]) == {"v1_scan"}
    assert run_id not in str(member_stock)

    [owner_stock] = si.collection(db_session, now=NOW, include_research=True, **asked)["stocks"]
    assert _sources(owner_stock["horizons"]["5"]["scores"]) == {"v1_scan", "brain"}


def test_a_non_owner_sees_only_the_member_visible_sources(db_session, models):
    """An allow list: a source that is not listed (a new one too) is owner-only."""
    _, sid = _ficto(db_session, models)
    for source in SOURCES:
        ledger.append_score(
            db_session,
            security_id=sid,
            session_date=D3,
            source=source,
            score=0.4,
            horizon_days=5,
            model_name=f"m-{source}",
        )

    member_read = si.detail(db_session, sid, now=NOW)
    owner_read = si.detail(db_session, sid, now=NOW, include_research=True)
    assert _sources(member_read["horizons"]["5"]["score_history"]) == MEMBER_SOURCES
    assert _sources(owner_read["horizons"]["5"]["score_history"]) == set(SOURCES)
    [listed] = si.collection(db_session, now=NOW, security_ids=[sid])["stocks"]
    assert _sources(listed["horizons"]["5"]["scores"]) == MEMBER_SOURCES


def test_a_hidden_row_does_not_show_through_the_list_limit(db_session, models):
    """`limit` and `truncated` count only what the reader may see."""
    _, sid = _ficto(db_session, models, sessions=(D3,), horizons=(5,))
    ledger.append_score(
        db_session, security_id=sid, session_date=D3, source="brain", score=0.6, horizon_days=5
    )

    block = si.detail(db_session, sid, now=NOW, limit=1)["horizons"]["5"]
    assert _sources(block["score_history"]) == {"v1_scan"} and block["truncated"] is False
    assert si.detail(db_session, sid, now=NOW, include_research=True, limit=1)["horizons"]["5"]["truncated"]
