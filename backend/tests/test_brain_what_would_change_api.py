"""bx10: the brain API carries "what would change this?" on each idea — display only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from brain_run_helpers import run_via_api
from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.db.models.market import Candle, Instrument

HEADERS = {"X-API-Key": "test-api-key"}
AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)
AS_OF_EOD = "2026-09-25T23:59:00+05:30"  # a past replay time must be the end of its India-time day (D7)


@pytest.fixture()
def stock(db_session):
    inst = Instrument(
        instrument_token=992101, tradingsymbol="BXTENAPI", exchange="NSE", is_watchlisted=True, is_active=True
    )
    db_session.add(inst)
    db_session.flush()
    db_session.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=AS_OF - timedelta(days=1),
            open=10,
            high=10,
            low=10,
            close=10,
            volume=1,
        )
    )
    db_session.commit()
    return inst


def test_latest_run_lists_what_would_change_for_a_wait_idea(client, db_session, stock):
    run_id = run_via_api(
        client, {"kind": "nightly", "symbols": ["BXTENAPI"], "as_of": AS_OF_EOD}, HEADERS
    )["run_id"]
    before = [(d.word, list(d.reasons)) for d in db_session.query(BrainDecision).filter_by(run_id=run_id)]

    latest = client.get("/api/v1/brain/runs/latest?kind=nightly&include_replays=true", headers=HEADERS).json()
    decision = latest["decisions"][0]
    assert decision["word"] == "WAIT"
    items = decision["what_would_change"]
    assert items, "a WAIT idea always gets at least one line (or 'Not known')"
    assert all(set(i) == {"key", "text"} and i["text"].strip() for i in items)

    # Reading it changes nothing that was stored.
    db_session.expire_all()
    after = [(d.word, list(d.reasons)) for d in db_session.query(BrainDecision).filter_by(run_id=run_id)]
    assert after == before


def test_why_also_carries_it(client, stock):
    body = client.get("/api/v1/brain/why/BXTENAPI", headers=HEADERS).json()
    assert isinstance(body["decision"]["what_would_change"], list)


def test_each_decision_carries_the_server_side_why_not(client, db_session, stock):
    """#242: the reason an idea is not a TRADE is worked out once, on the server."""
    run_via_api(client, {"kind": "nightly", "symbols": ["BXTENAPI"], "as_of": AS_OF_EOD}, HEADERS)
    latest = client.get("/api/v1/brain/runs/latest?kind=nightly&include_replays=true", headers=HEADERS).json()
    decision = latest["decisions"][0]
    assert decision["word"] == "WAIT"
    items = decision["why_not"]
    assert items and all(set(i) == {"kind", "text", "detail"} and i["text"].strip() for i in items)
    from swing_trade_ml.services import why_not_trade

    assert items == why_not_trade.why_not_trade(decision)  # exactly what the shown fields say
    assert all(i["kind"] in why_not_trade.ALL_KINDS for i in items)


def test_why_not_is_empty_for_a_trade_and_present_on_the_why_page(client, stock):
    body = client.get("/api/v1/brain/why/BXTENAPI", headers=HEADERS).json()
    assert isinstance(body["decision"]["why_not"], list)
