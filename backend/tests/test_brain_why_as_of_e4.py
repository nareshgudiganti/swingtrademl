"""INT-06 E4: the WHY answer is a fresh live run, so it says when it answered and what last night's
stored decision was, so a screen can say they may differ. No decision logic changes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from brain_m18_fixtures import DAY
from brain_m18_fixtures import decision as make_decision
from brain_m18_fixtures import run as make_run
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.strategies import brain as brain_strategy

HEADERS = {"X-API-Key": "test-api-key"}
SYMBOL = "WHYASOF"
AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)


@pytest.fixture()
def stock(db_session, monkeypatch):
    inst = Instrument(
        instrument_token=992377, tradingsymbol=SYMBOL, exchange="NSE", is_watchlisted=True, is_active=True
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
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)  # "today" for the nightly lookup
    return inst


def _why(client):
    r = client.get(f"/api/v1/brain/why/{SYMBOL}", headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_answer_says_when_it_was_made_in_ist(client, stock):
    body = _why(client)
    assert body["answered_as_of"].endswith("+05:30")
    assert datetime.fromisoformat(body["answered_as_of"]).tzinfo is not None


def test_a_stock_in_todays_nightly_carries_its_nightly_word(client, db_session, stock):
    nightly = make_run(db_session, "nightly-e4", DAY)
    make_decision(db_session, nightly.id, SYMBOL, "WATCH", kind="idea")
    db_session.commit()
    body = _why(client)
    assert body["nightly"] == {"word": "WATCH", "run_id": "nightly-e4"}
    live_word = body["decision"]["word"]
    assert live_word  # the live word is the run's own; the screen compares the two


def test_the_nightly_word_is_the_owners_overrule_when_there_is_one(client, db_session, stock):
    nightly = make_run(db_session, "nightly-e4b", DAY)
    make_decision(db_session, nightly.id, SYMBOL, "TRADE", overruled_word="WAIT", overrule_reason="results")
    db_session.commit()
    assert _why(client)["nightly"]["word"] == "WAIT"


def test_a_stock_not_in_the_nightly_has_no_nightly_word(client, db_session, stock):
    other = make_run(db_session, "nightly-e4c", DAY)
    make_decision(db_session, other.id, "SOMEOTHER", "TRADE")
    db_session.commit()
    assert _why(client)["nightly"] is None


def test_no_nightly_run_today_means_no_nightly_word(client, stock):
    assert _why(client)["nightly"] is None


def test_an_unknown_stock_answers_with_both_fields_empty(client):
    body = client.get("/api/v1/brain/why/NOSUCHE4", headers=HEADERS).json()
    assert body["answered_as_of"] is None and body["nightly"] is None


def test_a_stock_renamed_after_the_nightly_still_gets_the_right_nightly_word(client, db_session, monkeypatch):
    """The nightly stored its decision under the instrument's symbol (NEW). Asked by the symbol the history
    still shows today (OLD), the answer must read the nightly word of the resolved instrument, not of OLD."""
    from identity_fixtures import seed_renamed_stock
    from swing_trade_ml.brain import service
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.core.market_session import IST
    from swing_trade_ml.db.models.brain import BrainRun

    def fake_run_brain(db, *, kind, symbols, book):
        when = datetime(2026, 12, 4, 16, 0, tzinfo=IST)
        run = BrainRun(
            id="e4-ren", kind=kind, as_of=when, book=book, live=True, started_at=when, status="done", trace=[]
        )
        db.add(run)
        db.flush()
        return None, run.id

    monkeypatch.setattr(service, "run_brain", fake_run_brain)
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)
    r = seed_renamed_stock(db_session, renamed_on=(datetime.now(IST) + timedelta(days=1)).date())
    nightly = make_run(db_session, "nightly-e4-ren", DAY)
    make_decision(db_session, nightly.id, r.instrument.tradingsymbol, "WATCH", kind="idea")
    db_session.commit()
    body = client.get(f"/api/v1/brain/why/{r.old_symbol}", headers=HEADERS).json()
    assert body["nightly"] == {"word": "WATCH", "run_id": "nightly-e4-ren"}
