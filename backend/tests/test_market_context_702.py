# ruff: noqa: E501 (long lines in test code)
"""#702: one market-context record per brain run: the stored mode and reason, plus the key inputs read point in time
as of the run's own date (never today's live read; "not available" when a feed has nothing). Fictional data."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.feeds import InstitutionalFlow
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import market_context

OWNER = {"X-API-Key": "test-api-key"}
RUN_DAY = date(1999, 6, 7)  # a Monday long before any stored market data, so no other test or real feed can show
RUN_AT = datetime.combine(RUN_DAY, time(15, 50), tzinfo=IST)
TYPED = "Owner paused new buys: my broker is moving my account, ring Sam."


@pytest.fixture(autouse=True)
def _brain_on(monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)


def _day(i: int) -> datetime:
    return datetime.combine(RUN_DAY - timedelta(days=i), time(0, 0), tzinfo=IST).astimezone(UTC)


def _series(db, symbol: str, token: int, closes: list[float], *, newest_day_offset: int = 0) -> None:
    """`closes` oldest first; the newest is `newest_day_offset` days before the run day (negative = after it)."""
    inst = Instrument(instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_active=True)
    db.add(inst)
    db.flush()
    n = len(closes)
    for k, c in enumerate(closes):
        db.add(
            Candle(
                instrument_id=inst.id, interval="day", ts=_day(newest_day_offset + (n - 1 - k)), open=c, high=c,
                low=c, close=c, volume=1000,
            )
        )  # fmt: skip
    db.flush()


def _feeds(db):
    _series(db, "NIFTY 50", 702_001, [20_000 + 10 * i for i in range(260)])  # a steady rise
    _series(db, "INDIA VIX", 702_002, [15.0] * 59 + [14.2])
    for d in range(20):
        db.add(InstitutionalFlow(trade_date=RUN_DAY - timedelta(days=d), category="FII", buy_value=1.0, sell_value=1.0,
                                 net_value=-100.0 if d < 5 else 50.0))  # fmt: skip
    db.flush()


def _run(db, run_id="mc-1", mode="DEFENSIVE", headline="The brain waits for a second day."):
    run = BrainRun(
        id=run_id, kind="nightly", as_of=RUN_AT, book="paper", live=True, started_at=RUN_AT, status="done",
        banner_mode=mode, banner_headline=headline, finished_at=RUN_AT,
    )  # fmt: skip
    db.add(run)
    db.flush()
    return run


def _as(db, username, role):
    user = User(username=username, hashed_password="x", is_active=True, role=role, plan="pro")
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.fixture(autouse=True)
def _fresh_cache():
    market_context._CACHE.clear()
    yield
    market_context._CACHE.clear()


def test_mode_and_reason_are_the_stored_banner_and_the_inputs_are_read_as_of_the_run(db_session):
    _feeds(db_session)
    # A bar AFTER the run's day (a later write) must never change what the run saw.
    _series(db_session, "NIFTY 50 LATE", 702_003, [1.0])  # unrelated symbol: ignored
    rec = market_context.market_context(db_session, _run(db_session))
    assert (rec["mode"], rec["reason"]) == ("DEFENSIVE", "The brain waits for a second day.")
    inp = rec["inputs"]
    assert inp["index_close"] == pytest.approx(20_000 + 10 * 259)
    assert inp["trend"] == "up"
    assert inp["vix"] == pytest.approx(14.2)
    assert inp["fii_net_5d_cr"] == pytest.approx(-500.0)  # the last five sessions, hand-added
    assert rec["label"] == "Reconstructed from stored feeds for this run (not stored at decision time)"


def test_a_bar_after_the_runs_day_is_not_seen(db_session):
    _feeds(db_session)
    first = market_context.market_context(db_session, _run(db_session, "mc-a"))["inputs"]["index_close"]
    inst = db_session.query(Instrument).filter_by(tradingsymbol="NIFTY 50").one()
    db_session.add(
        Candle(instrument_id=inst.id, interval="day", ts=_day(-3), open=1, high=1, low=1, close=1, volume=1)
    )
    db_session.flush()
    market_context._CACHE.clear()
    again = market_context.market_context(db_session, _run(db_session, "mc-b"))["inputs"]["index_close"]
    assert first == again == pytest.approx(20_000 + 10 * 259)


def test_a_feed_with_nothing_is_not_available_never_another_source(db_session):
    rec = market_context.market_context(db_session, _run(db_session))  # no market data stored at all
    assert all(v is None for v in rec["inputs"].values())
    assert set(rec["not_available"]) == set(market_context.INPUT_NAMES)
    assert (rec["mode"], rec["reason"]) == ("DEFENSIVE", "The brain waits for a second day.")


def test_breadth_without_watchlist_history_is_listed_as_not_available(db_session):
    _feeds(db_session)
    rec = market_context.market_context(db_session, _run(db_session))
    assert "breadth_pct" in rec["not_available"] and rec["inputs"]["breadth_pct"] is None
    assert "vix" not in rec["not_available"]


def test_the_endpoint_serves_the_record_and_a_non_owner_never_reads_the_typed_pause_text(client, db_session):
    _feeds(db_session)
    _run(db_session, "mc-pause", "NO_NEW_TRADES", TYPED)
    owner = client.get("/api/v1/brain/runs/mc-pause/market", headers=OWNER)
    assert owner.status_code == 200 and owner.json()["reason"] == TYPED
    for role in ("member", "tester"):
        r = client.get("/api/v1/brain/runs/mc-pause/market", headers=_as(db_session, f"mc-{role}", role))
        assert r.status_code == 200
        assert r.json()["reason"] == "New buys are paused." and "ring Sam" not in r.text
        assert r.json()["inputs"]["vix"] == pytest.approx(14.2)
    assert client.get("/api/v1/brain/runs/nope/market", headers=OWNER).status_code == 404


def test_the_record_says_it_is_reconstructed_and_names_the_run_its_time_and_every_feed(db_session):
    _feeds(db_session)
    rec = market_context.market_context(db_session, _run(db_session, "mc-label"))
    assert rec["reconstructed"] is True
    assert rec["label"] == "Reconstructed from stored feeds for this run (not stored at decision time)"
    assert rec["run_id"] == "mc-label"
    assert rec["run_at_ist"] == "1999-06-07T15:50+05:30"  # the run's own time, in IST
    feeds = {f["feed"]: f for f in rec["feeds"]}
    assert set(feeds) == {"nifty", "vix", "breadth", "fii"}
    assert feeds["nifty"]["source"] == "NIFTY 50 daily candles"
    assert feeds["nifty"]["latest_date"] == RUN_DAY.isoformat() and feeds["nifty"]["missing"] is False
    assert (
        feeds["vix"]["source"] == "INDIA VIX daily candles"
        and feeds["vix"]["latest_date"] == RUN_DAY.isoformat()
    )
    assert (
        feeds["fii"]["source"].startswith("institutional flows")
        and feeds["fii"]["latest_date"] == RUN_DAY.isoformat()
    )
    assert feeds["nifty"]["inputs"] == ["index_close", "trend", "volatility"]
    # No watchlist history in this fixture: the breadth feed is missing, and so is that one input.
    assert feeds["breadth"]["missing"] is True and feeds["breadth"]["latest_date"] is None
    assert rec["missing"]["breadth_pct"] is True and rec["missing"]["vix"] is False


def test_every_missing_flag_is_raised_when_nothing_is_stored(db_session):
    rec = market_context.market_context(db_session, _run(db_session, "mc-none"))
    assert rec["label"].startswith(
        "Reconstructed from stored feeds"
    )  # still labelled, even with nothing to show
    assert all(rec["missing"].values()) and set(rec["missing"]) == set(market_context.INPUT_NAMES)
    assert all(f["missing"] and f["latest_date"] is None for f in rec["feeds"])


def test_a_feed_that_stopped_early_shows_its_own_latest_date(db_session):
    """NIFTY stored only up to 3 days before the run: the record says so (the date), it does not pretend to be fresh."""
    _series(db_session, "NIFTY 50", 702_011, [20_000 + 10 * i for i in range(260)], newest_day_offset=3)
    rec = market_context.market_context(db_session, _run(db_session, "mc-old"))
    nifty = next(f for f in rec["feeds"] if f["feed"] == "nifty")
    assert nifty["latest_date"] == (RUN_DAY - timedelta(days=3)).isoformat() and nifty["missing"] is False


_real_latest_flow_day = market_context._latest_flow_day


def test_one_failed_feed_read_keeps_the_others_and_is_not_cached_so_it_recovers(db_session, monkeypatch):
    _feeds(db_session)
    run = _run(db_session)

    def broken(db, upto):
        raise RuntimeError("flow table briefly unreadable")

    monkeypatch.setattr(market_context, "_latest_flow_day", broken)
    rec = market_context.market_context(db_session, run)
    # The failed feed reads as unavailable, never as a value; the feeds that read fine stay.
    assert rec["inputs"]["fii_net_5d_cr"] is None and "fii_net_5d_cr" in rec["not_available"]
    assert next(f for f in rec["feeds"] if f["feed"] == "fii")["missing"] is True
    assert rec["inputs"]["vix"] == pytest.approx(14.2)
    assert rec["inputs"]["trend"] == "up"
    cached = market_context._CACHE[(run.id, str(run.finished_at))]
    assert "fii" not in cached and {"nifty", "vix"} <= set(cached)

    monkeypatch.setattr(market_context, "_latest_flow_day", _real_latest_flow_day)
    again = market_context.market_context(db_session, run)  # the feed recovered: the same run now shows it
    assert again["inputs"]["fii_net_5d_cr"] == pytest.approx(-500.0)
    assert "fii_net_5d_cr" not in again["not_available"]
    assert again["inputs"]["vix"] == pytest.approx(14.2)
