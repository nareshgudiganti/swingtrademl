"""INT-06 WHY moment: asked about a past day, the WHY answer reads that day's stored nightly decision.
It never runs the brain "as of now" for a past date, and says plainly that it is the stored answer."""

from __future__ import annotations

from datetime import timedelta

import pytest

from brain_m18_fixtures import DAY
from brain_m18_fixtures import decision as make_decision
from brain_m18_fixtures import run as make_run
from swing_trade_ml.brain import service
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.strategies import brain as brain_strategy

HEADERS = {"X-API-Key": "test-api-key"}
SYMBOL = "WHYPAST"


@pytest.fixture()
def stock(db_session, monkeypatch):
    db_session.add(
        Instrument(
            instrument_token=992378, tradingsymbol=SYMBOL, exchange="NSE", is_watchlisted=True, is_active=True
        )
    )
    db_session.commit()
    ran = []

    def boom(*a, **k):
        ran.append(1)
        raise AssertionError("a past-date answer must not run the brain")

    monkeypatch.setattr(service, "run_brain", boom)
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY + timedelta(days=5))
    return ran


def _why(client, on):
    r = client.get(f"/api/v1/brain/why/{SYMBOL}", params={"on": on}, headers=HEADERS)
    return r


def test_a_past_date_reads_that_days_stored_decision(client, db_session, stock):
    nightly = make_run(db_session, "past-1", DAY)
    make_decision(db_session, nightly.id, SYMBOL, "WATCH", kind="idea")
    db_session.commit()
    r = _why(client, DAY.isoformat())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stored_for"] == DAY.isoformat()
    assert body["run_id"] == "past-1"
    assert body["decision"]["word"] == "WATCH"
    assert body["nightly"] == {"word": "WATCH", "run_id": "past-1"}
    assert body["answered_as_of"].endswith("+05:30")
    assert stock == []  # the brain was never run


def test_a_past_date_with_no_stored_run_says_so_and_runs_nothing(client, db_session, stock):
    body = _why(client, DAY.isoformat()).json()
    assert body["stored_for"] == DAY.isoformat()
    assert body["run_id"] is None and body["decision"] is None and body["nightly"] is None
    assert "no stored" in body["note"].lower()


def test_a_past_date_where_the_stock_was_not_named_has_no_decision(client, db_session, stock):
    nightly = make_run(db_session, "past-2", DAY)
    make_decision(db_session, nightly.id, "SOMEOTHER", "TRADE")
    db_session.commit()
    body = _why(client, DAY.isoformat()).json()
    assert body["run_id"] == "past-2" and body["decision"] is None


def test_a_future_date_is_refused(client, db_session, stock):
    future = (DAY + timedelta(days=30)).isoformat()
    assert _why(client, future).status_code == 422


def test_the_owner_reads_a_stored_holding_answer(client, db_session, stock):
    nightly = make_run(db_session, "past-3", DAY)
    make_decision(db_session, nightly.id, SYMBOL, "HOLD", kind="holding")
    db_session.commit()
    body = _why(client, DAY.isoformat()).json()  # the API key is the owner
    assert body["decision"]["word"] == "HOLD"


def test_a_stock_renamed_after_the_day_answers_under_both_names(client, db_session, monkeypatch):
    from datetime import date

    from identity_fixtures import seed_renamed_stock

    day = date(2026, 11, 2)
    monkeypatch.setattr(service, "run_brain", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no run")))
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: date(2026, 11, 20))
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    nightly = make_run(db_session, "past-ren", day)
    make_decision(db_session, nightly.id, r.old_symbol, "WATCH", kind="idea")  # named OLD on that day
    db_session.commit()
    for asked in (r.old_symbol, r.new_symbol):
        url = f"/api/v1/brain/why/{asked}"
        body = client.get(url, params={"on": day.isoformat()}, headers=HEADERS).json()
        assert body["run_id"] == "past-ren", asked
        assert body["decision"]["word"] == "WATCH", asked
