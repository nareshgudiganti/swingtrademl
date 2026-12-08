
"""#768 (target architecture §8 scenario 13): an outside provider TIMES OUT.

Each test makes one provider time out on every call and follows it to what the owner sees:
  NSE feeds   -> each fetch is retried, every feed's failure is kept apart, and the job sends one plain alert.
  Kite quotes -> a price read falls back to the stored price; a paper BUY on a stale price in market hours is
                 refused with a stated reason; an exit still gets the freshest known price.
  Telegram    -> the urgent alert is retried twice, then recorded, and the ops digest says so in plain words.
No real network, no real waiting, fictional symbols. Tests only: no app code is changed.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import requests

from swing_trade_ml.brokers import paper
from swing_trade_ml.core import http_client
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import TransactionType
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.market import Candle, Quote
from swing_trade_ml.notifications import failure_log
from swing_trade_ml.notifications import telegram as tg
from swing_trade_ml.notifications.telegram import TelegramNotifier
from swing_trade_ml.services import market_feeds, ops_digest
from swing_trade_ml.workers import jobs
from test_portfolio_risk_layer import _instrument

# ------------------------------------------------------------------ NSE feeds time out

FEEDS = ("delivery", "deals", "institutional_flows", "upcoming_events", "restrictions")


@pytest.fixture()
def nse_times_out(monkeypatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        raise httpx.ReadTimeout("provider did not answer (test)")

    monkeypatch.setattr(http_client, "_TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(http_client, "_sleep", lambda s: None)
    return calls


def test_a_timed_out_nse_fetch_is_tried_three_times_then_reported_as_a_timeout(nse_times_out):
    with pytest.raises(http_client.HttpError) as ei:
        market_feeds.fetch("https://nse.test/file.csv?token=x")
    assert ei.value.kind == "timeout" and ei.value.retryable
    assert len(nse_times_out) == 3  # the first try and two retries
    assert "token" not in str(ei.value)  # the query never reaches a message


def test_every_feed_timing_out_is_recorded_per_feed_and_never_raises(db_session, nse_times_out):
    run = market_feeds.run_daily_feeds(db_session, today=date(2026, 12, 2))
    assert set(run.errors) == set(FEEDS), run.errors
    assert all("ReadTimeout" in err for err in run.errors.values()), run.errors
    assert run.added == {}  # nothing was stored, so the dates on file stay old: the data reads as stale


def test_the_feed_job_sends_one_plain_alert_naming_each_timed_out_feed(
    db_session, nse_times_out, monkeypatch
):
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(jobs, "session_scope", lambda: contextlib.nullcontext(db_session))
    monkeypatch.setattr(
        jobs.notifier, "send_sync", lambda text, event="system", *a, **k: sent.append((text, event))
    )
    jobs.job_daily_market_feeds(final=True)  # must not raise
    assert len(sent) == 1, sent
    text, event = sent[0]
    assert "Market data feed problem" in text and event == "error"
    for feed in FEEDS:
        assert f"{feed}: ReadTimeout" in text, text
    assert "no delivery data yet" in text  # the final run also says the day's file is still missing


# ------------------------------------------------------------------ Kite quotes time out

# Wed 2 Dec 2026, 11:00 IST: the market is open.
IN_SESSION = datetime(2026, 12, 2, 5, 30, tzinfo=UTC)


@pytest.fixture()
def kite_times_out(monkeypatch):
    """A logged-in Kite session whose quote call times out. The broker module is replaced, not changed."""
    calls: list[list[str]] = []

    def get_ltp(symbols, db):
        calls.append(list(symbols))
        raise requests.exceptions.ReadTimeout("Kite quotes did not answer (test)")

    monkeypatch.setattr(paper, "kite_broker", SimpleNamespace(is_authenticated=True, get_ltp=get_ltp))
    return calls


def _stock_with_an_old_quote(db, symbol: str, quote_age: timedelta):
    inst = _instrument(db, symbol)
    db.add(Quote(instrument_id=inst.id, last_price=101.5, close=100.0, ts=IN_SESSION - quote_age))
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=datetime(2026, 12, 1, tzinfo=IST),
            open=99,
            high=101,
            low=98,
            close=100.0,
            volume=1000,
        )
    )
    db.flush()
    return inst


def test_a_kite_quote_timeout_falls_back_to_the_stored_price_and_never_raises(db_session, kite_times_out):
    _stock_with_an_old_quote(db_session, "TMOQA", timedelta(minutes=40))
    prices = paper.PaperBroker().get_ltp(["NSE:TMOQA"], db_session)
    assert kite_times_out  # Kite was asked first
    assert prices.get("NSE:TMOQA") in (101.5, 100.0)  # the stored quote or the stored close, never an error


def test_a_paper_buy_is_refused_with_a_plain_reason_when_the_quote_timed_out_and_the_saved_price_is_old(
    db_session, kite_times_out
):
    _stock_with_an_old_quote(db_session, "TMOQB", timedelta(minutes=40))
    price, reason, _ = paper.PaperBroker()._price_for_fill(
        "TMOQB", "NSE", db_session, TransactionType.BUY, now=IN_SESSION
    )
    assert price is None
    assert "older than 15 minutes" in reason and "no paper fill was made" in reason


def test_an_exit_still_gets_the_freshest_known_price_when_the_quote_timed_out(db_session, kite_times_out):
    _stock_with_an_old_quote(db_session, "TMOQC", timedelta(minutes=40))
    price, reason, _ = paper.PaperBroker()._price_for_fill(
        "TMOQC", "NSE", db_session, TransactionType.SELL, now=IN_SESSION
    )
    assert price == 101.5 and reason is None  # refusing an exit would leave a losing position open


def test_a_fresh_saved_quote_is_still_used_when_the_live_call_times_out(db_session, kite_times_out):
    _stock_with_an_old_quote(db_session, "TMOQD", timedelta(minutes=2))
    price, reason, _ = paper.PaperBroker()._price_for_fill(
        "TMOQD", "NSE", db_session, TransactionType.BUY, now=IN_SESSION
    )
    assert price == 101.5 and reason is None


# ------------------------------------------------------------------ Telegram times out


@pytest.fixture()
def telegram_times_out(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_DIR", str(tmp_path))
    calls: list[str] = []

    class TimingOutClient:
        def __init__(self, *a, **k) -> None: ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            calls.append("post")
            raise httpx.ReadTimeout("Telegram did not answer (test)")

    spawned: list = []
    monkeypatch.setattr(tg.httpx, "AsyncClient", TimingOutClient)
    monkeypatch.setattr(tg, "_spawn", lambda make: spawned.append(make))

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(tg, "_sleep", no_wait)
    monkeypatch.setattr(TelegramNotifier, "enabled", property(lambda self: True))
    n = TelegramNotifier()
    n._token, n._chat_id = "000000:FICTIONAL-TOKEN", "1"
    return n, calls, spawned


def test_a_timed_out_urgent_alert_is_retried_twice_then_recorded(telegram_times_out):
    n, calls, spawned = telegram_times_out
    assert asyncio.run(n.send("Stop-loss reached for TMOQA (fictional)", "signal")) is False
    assert len(spawned) == 1  # the retries run in the background, never blocking the job that sent it
    asyncio.run(spawned[0]())
    assert len(calls) == 3
    (entry,) = failure_log.needing_attention()
    assert entry["state"] == failure_log.GAVE_UP and entry["attempts"] == 3
    assert entry["reason"] == "network error (ReadTimeout)"


def test_the_digest_says_in_plain_words_that_a_timed_out_alert_never_arrived(db_session, telegram_times_out):
    n, _calls, spawned = telegram_times_out
    asyncio.run(n.send("Stop-loss reached for TMOQB (fictional)", "signal"))
    asyncio.run(spawned[0]())
    digest = ops_digest.build_digest(db_session)
    assert digest["all_clear"] is False
    line = next(x for x in digest["needs_attention"] if "Telegram" in x)
    assert "was not delivered after retries" in line and "ReadTimeout" in line, line
    assert "FICTIONAL-TOKEN" not in repr(digest)  # the token is part of the URL and never reaches the record
