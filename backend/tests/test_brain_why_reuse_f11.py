"""V2-M04-T01 F11: GET /brain/why/{symbol} for today must not run and store a fresh brain run on every call.
A recent finished run for the same stock and book is reused; an old, failed or other-book run is not."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from brain_m18_fixtures import DAY
from brain_m18_fixtures import decision as make_decision
from swing_trade_ml.api.v1.endpoints.brain import _recent_why_run
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.strategies import brain as brain_strategy

HEADERS = {"X-API-Key": "test-api-key"}
SYMBOL = "WHYREUSE"
AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)


@pytest.fixture()
def stock(db_session, monkeypatch):
    inst = Instrument(
        instrument_token=992391, tradingsymbol=SYMBOL, exchange="NSE", is_watchlisted=True, is_active=True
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
    monkeypatch.setattr(brain_strategy, "today_ist", lambda: DAY)
    return inst


def _why(client, book="paper"):
    r = client.get(f"/api/v1/brain/why/{SYMBOL}?book={book}", headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _why_runs(db, book="paper") -> int:
    db.expire_all()
    return db.scalar(
        select(func.count()).select_from(BrainRun).where(BrainRun.kind == "why", BrainRun.book == book)
    )


def test_a_second_call_reuses_the_first_run(client, db_session, stock):
    first = _why(client)
    second = _why(client)
    assert first["run_id"] is not None
    assert second["run_id"] == first["run_id"]
    assert _why_runs(db_session) == 1


def test_an_old_run_is_not_reused(client, db_session, stock):
    first = _why(client)
    db_session.expire_all()
    run = db_session.get(BrainRun, first["run_id"])
    run.started_at = datetime.now(UTC) - timedelta(minutes=30)
    db_session.commit()
    second = _why(client)
    assert second["run_id"] != first["run_id"]
    assert _why_runs(db_session) == 2


def test_a_failed_run_is_not_reused(client, db_session, stock):
    first = _why(client)
    db_session.expire_all()
    db_session.get(BrainRun, first["run_id"]).status = "failed"
    db_session.commit()
    assert _why(client)["run_id"] != first["run_id"]


def test_the_other_book_is_not_reused(client, db_session, stock):
    first = _why(client, "paper")
    db_session.expire_all()
    db_session.get(BrainRun, first["run_id"]).book = "live"
    db_session.commit()
    assert _why(client, "paper")["run_id"] != first["run_id"]


IST = ZoneInfo("Asia/Kolkata")


def _seed(db, run_id, symbol, when, *, kind="idea", book="paper"):
    db.add(BrainRun(id=run_id, kind="why", as_of=when, book=book, live=True, started_at=when, status="done"))
    db.flush()
    make_decision(db, run_id, symbol, "WATCH", kind=kind)
    db.commit()


def test_a_run_from_before_midnight_ist_is_not_reused_after_it(db_session, stock):
    before = datetime(2026, 12, 19, 23, 58, tzinfo=IST)
    _seed(db_session, "why-late", SYMBOL, before)
    just_before = datetime(2026, 12, 19, 23, 59, tzinfo=IST)
    assert _recent_why_run(db_session, SYMBOL, "paper", now=just_before) == "why-late"  # same IST day: reused
    after = datetime(2026, 12, 20, 0, 2, tzinfo=IST)  # four minutes later, inside the window, next IST day
    assert _recent_why_run(db_session, SYMBOL, "paper", now=after) is None


def test_the_midnight_ist_edge_is_exact(db_session, stock):
    """Pins the IST day boundary of the reuse rule (#1048 review Minor): the day starts at 00:00:00.000 IST,
    a run stamped exactly then belongs to the new day, one a microsecond earlier belongs to the old day."""
    midnight = datetime(2026, 12, 20, 0, 0, 0, tzinfo=IST)
    # A run stamped exactly at 00:00:00 IST is on the new day: reused two minutes later, and at that instant.
    _seed(db_session, "why-at-midnight", SYMBOL, midnight)
    assert _recent_why_run(db_session, SYMBOL, "paper", now=midnight) == "why-at-midnight"
    later = midnight + timedelta(minutes=2)
    assert _recent_why_run(db_session, SYMBOL, "paper", now=later) == "why-at-midnight"
    # The last instant of the old day is not on the new day: not reused after midnight, within 5 minutes.
    _seed(db_session, "why-last-instant", SYMBOL, midnight - timedelta(microseconds=1), book="live")
    assert (
        _recent_why_run(db_session, SYMBOL, "live", now=midnight - timedelta(microseconds=1))
        == "why-last-instant"
    )
    assert _recent_why_run(db_session, SYMBOL, "live", now=midnight + timedelta(minutes=1)) is None


def test_a_run_stamped_for_the_next_ist_day_is_not_reused_on_this_one(db_session, stock):
    """The day end is exclusive: a run whose as_of is exactly the next midnight is the next day's run."""
    next_midnight = datetime(2026, 12, 21, 0, 0, 0, tzinfo=IST)
    _seed(db_session, "why-next-day", SYMBOL, next_midnight, book="live")
    now = next_midnight - timedelta(seconds=30)
    assert _recent_why_run(db_session, SYMBOL, "live", now=now) is None


def test_a_run_for_another_stock_is_not_reused(client, db_session, stock):
    _seed(db_session, "why-other", "OTHERSTK", datetime.now(UTC))
    body = _why(client)
    assert body["run_id"] != "why-other"


def test_a_member_reusing_an_owner_started_run_sees_no_holding_and_no_trace(client, db_session, stock):
    from test_tenant_isolation import make_user

    _seed(db_session, "why-held", SYMBOL, datetime.now(UTC), kind="holding")
    _, member = make_user(db_session, "f11-member", role="member", plan="pro")
    db_session.commit()
    owner_body = _why(client)  # the API key is the owner: reuses the seeded run and sees the holding
    assert owner_body["run_id"] == "why-held"
    assert owner_body["decision"] is not None
    r = client.get(f"/api/v1/brain/why/{SYMBOL}", headers=member)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["run_id"] == "why-held"
    assert body["decision"] is None
    assert body["trace"] == []
