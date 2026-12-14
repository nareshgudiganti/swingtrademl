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


# R04-T01 follow-up: the past-day answer names the stock's permanent id (`security_id`), looked up from the
# dated symbol history for that day. Additive: the notes, the access rule and the live answer are unchanged.


@pytest.fixture()
def renamed(db_session, monkeypatch):
    from datetime import date

    from identity_fixtures import seed_renamed_stock

    monkeypatch.setattr(service, "run_brain", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no run")))
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: date(2026, 11, 20))
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    db_session.commit()
    return r


def _past(client, symbol, day):
    r = client.get(f"/api/v1/brain/why/{symbol}", params={"on": day.isoformat()}, headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def test_old_and_new_symbols_give_the_same_permanent_id_on_their_own_days(client, db_session, renamed):
    from datetime import date

    from swing_trade_ml.services.identity import resolve

    before, after = date(2026, 11, 2), date(2026, 11, 16)  # traded as OLD, then as NEW
    assert resolve(db_session, symbol=renamed.old_symbol, on_date=before) == renamed.security_id
    assert resolve(db_session, symbol=renamed.new_symbol, on_date=after) == renamed.security_id
    make_decision(db_session, make_run(db_session, "sid-before", before).id, renamed.old_symbol, "WATCH")
    make_decision(db_session, make_run(db_session, "sid-after", after).id, renamed.new_symbol, "TRADE")
    db_session.commit()

    old_then = _past(client, renamed.old_symbol, before)
    new_now = _past(client, renamed.new_symbol, after)
    assert old_then["decision"]["word"] == "WATCH" and new_now["decision"]["word"] == "TRADE"
    assert old_then["security_id"] == new_now["security_id"] == renamed.security_id
    # Today's name asked for a day before the rename is the same stock too.
    assert _past(client, renamed.new_symbol, before)["security_id"] == renamed.security_id


def test_a_known_stock_keeps_its_id_when_there_is_no_stored_answer(client, db_session, renamed):
    from datetime import date

    day = date(2026, 11, 2)
    no_run = _past(client, renamed.new_symbol, day)
    assert no_run["run_id"] is None and no_run["decision"] is None
    assert no_run["note"] == f"There is no stored brain run for {day.isoformat()}."
    assert no_run["security_id"] == renamed.security_id

    make_decision(db_session, make_run(db_session, "sid-other", day).id, "SOMEOTHER", "TRADE")
    db_session.commit()
    not_named = _past(client, renamed.new_symbol, day)
    assert not_named["run_id"] == "sid-other" and not_named["decision"] is None
    assert not_named["note"] == "The brain's run that day did not name this stock."
    assert not_named["security_id"] == renamed.security_id


def test_a_symbol_that_does_not_resolve_has_a_null_id(client, db_session, renamed):
    from datetime import date

    day = date(2026, 11, 2)
    body = _past(client, "NOSUCHSTOCKFX", day)
    assert body["security_id"] is None
    assert body["decision"] is None and "no stored" in body["note"].lower()


def test_a_stock_not_listed_yet_on_the_day_has_a_null_id(client, db_session, monkeypatch):
    from datetime import date

    from swing_trade_ml.services.identity import writer

    monkeypatch.setattr(brain_strategy, "today_ist", lambda: date(2026, 11, 20))
    sid = writer.create_security(db_session, name="Late Listing Fixture Ltd")
    writer.set_symbol(db_session, sid, "LATELISTFX", date(2026, 11, 10))
    db_session.commit()
    assert _past(client, "LATELISTFX", date(2026, 11, 2))["security_id"] is None
    assert _past(client, "LATELISTFX", date(2026, 11, 12))["security_id"] == sid


def test_a_customer_still_cannot_see_a_stored_holding_but_gets_the_id(client, db_session, renamed):
    from datetime import date

    from swing_trade_ml.api.deps import Principal, get_principal
    from swing_trade_ml.db.models.session import User

    day = date(2026, 11, 16)
    make_decision(
        db_session, make_run(db_session, "sid-hold", day).id, renamed.new_symbol, "HOLD", kind="holding"
    )
    member = User(username="r04-sid-member", hashed_password="x", is_active=True, role="member", plan="pro")
    db_session.add(member)
    db_session.commit()
    client.app.dependency_overrides[get_principal] = lambda: Principal(user=member)
    try:
        body = _past(client, renamed.new_symbol, day)
    finally:
        client.app.dependency_overrides.pop(get_principal, None)
    assert body["decision"] is None and body["trace"] == []
    assert body["note"] == "The brain's run that day did not name this stock."
    assert body["security_id"] == renamed.security_id


def test_todays_live_answer_is_unchanged(client, db_session, stock):
    """Only the past-day answer gains the field; the live answer's keys stay as they were."""
    body = client.get("/api/v1/brain/why/NOSUCHSTOCKFX", headers=HEADERS).json()
    assert "security_id" not in body
