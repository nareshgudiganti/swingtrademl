# ruff: noqa: E501 (long plain-English test text)
"""#770 (Service 1 gap 4): one point-in-time universe eligibility step.

For a date, which stocks the brain may consider for a new idea, and a plain reason code for each one it may not.
It reads only through `DatedReader` and reuses the frozen gates as they are (the universe, M01 freshness, M07's
"no price", M13's calendar and M08's avoid situations); it edits none of them and decides nothing about trades.

These are characterization tests: each gate is pinned to what the brain does today. Fictional ELG* stocks only.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from itertools import count
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from brain_m18_fixtures import v1_strategy
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.core.market_session import is_trading_day, previous_trading_day
from swing_trade_ml.db.models.feeds import TradingRestriction, UpcomingEvent
from swing_trade_ml.db.models.market import Candle, Instrument, WatchlistSnapshot
from swing_trade_ml.services import universe_eligibility as ue
from swing_trade_ml.services.universe_eligibility import Reason

IST = ZoneInfo("Asia/Kolkata")
DAY = date(2026, 11, 25)  # a Wednesday
AS_OF = datetime(2026, 11, 25, 13, 0, tzinfo=UTC)  # 18:30 IST, after the day's bar is in
BEFORE = AS_OF - timedelta(days=3)  # a row stored before the run
AFTER = AS_OF + timedelta(days=1)  # a row stored after the run: a future the run cannot see
_TOKEN = count(9_770_000)


def _inst(db, symbol, *, watch=False, active=True):
    inst = Instrument(
        instrument_token=next(_TOKEN),
        tradingsymbol=symbol,
        name=f"{symbol} Limited",
        exchange="NSE",
        instrument_type="EQ",
        is_watchlisted=watch,
        is_active=active,
    )
    db.add(inst)
    db.flush()
    return inst


def _bars(db, inst, last_day=DAY, n=230, close=100.0):
    day = last_day
    for _ in range(n):
        ts = datetime(day.year, day.month, day.day, tzinfo=IST)
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=ts,
                open=close,
                high=close + 1,
                low=close - 1,
                close=close,
                volume=1000,
            )
        )
        day = previous_trading_day(day)
    db.flush()


def _scan(db, symbols, name="elg-v1"):
    s = v1_strategy(db, name=name)
    s.symbols = list(symbols)
    db.flush()
    return s


def _trading_days_ahead(n):
    d = DAY
    while n:
        d += timedelta(days=1)
        if is_trading_day(d):
            n -= 1
    return d


def _by_symbol(result):
    return {s.symbol: s for s in result.stocks}


def _run(db, live=False, as_of=AS_OF):
    return ue.universe_eligibility(db, as_of, live=live)


# ------------------------------------------------------------------------------- characterization


def test_a_followed_stock_with_fresh_prices_and_no_events_is_eligible(db_session):
    _bars(db_session, _inst(db_session, "ELGOK", watch=True))
    db_session.add(WatchlistSnapshot(snapshot_date=DAY, symbol="ELGOK"))
    db_session.flush()
    stock = _by_symbol(_run(db_session))["ELGOK"]
    assert stock.eligible and stock.reasons == ()
    assert "ELGOK" in _run(db_session).eligible


def test_the_stocks_looked_at_are_exactly_the_brains_universe(db_session):
    """Behaviour unchanged: the step looks at the same stocks `DatedReader.universe()` gives the brain, live and replay."""
    _bars(db_session, _inst(db_session, "ELGWATCH", watch=True))
    _bars(db_session, _inst(db_session, "ELGSCAN"))
    _inst(db_session, "ELGGONE", active=False)
    _scan(db_session, ["ELGSCAN", "ELGGONE", "ELGNOSUCH"])
    db_session.add(WatchlistSnapshot(snapshot_date=DAY, symbol="ELGWATCH"))
    db_session.flush()
    for live in (True, False):
        result = _run(db_session, live=live)
        looked_at = {
            s.symbol
            for s in result.stocks
            if not set(s.reasons) & {Reason.UNKNOWN_STOCK, Reason.LISTING_INACTIVE}
        }
        assert looked_at == set(DatedReader(db_session, AS_OF, live).universe())
        assert {"ELGWATCH", "ELGSCAN"} <= set(result.eligible)


def test_a_scanned_stock_that_is_not_listed_or_no_longer_trades_says_why(db_session):
    _inst(db_session, "ELGOLD", active=False)
    _scan(
        db_session, ["ELGOLD", "elgnone"]
    )  # strategies store symbols in any case; the brain upper-cases them
    stocks = _by_symbol(_run(db_session))
    assert stocks["ELGOLD"].reasons == (Reason.LISTING_INACTIVE,)
    assert stocks["ELGNONE"].reasons == (Reason.UNKNOWN_STOCK,)
    assert not stocks["ELGOLD"].eligible and not stocks["ELGNONE"].eligible


def test_a_stock_with_no_prices_is_refused_for_no_price(db_session):
    """M07 refuses a liked stock with no price ("NO_PRICE") before it looks at quality."""
    _inst(db_session, "ELGNOBAR")
    _scan(db_session, ["ELGNOBAR"])
    assert _by_symbol(_run(db_session))["ELGNOBAR"].reasons == (Reason.NO_PRICE,)


def test_a_stock_whose_last_price_is_old_is_refused_for_stale_data(db_session):
    """M01 marks it not fresh; M07 refuses it ("DATA"). The detail is M01's own plain text."""
    _bars(db_session, _inst(db_session, "ELGSTALE"), last_day=date(2026, 11, 20))
    _scan(db_session, ["ELGSTALE"])
    stock = _by_symbol(_run(db_session))["ELGSTALE"]
    assert stock.reasons == (Reason.DATA_NOT_FRESH,)
    assert any("Last price is from 20 Nov 2026" in d for d in stock.details)


def test_results_within_the_window_put_the_stock_in_an_event_window(db_session):
    _bars(db_session, _inst(db_session, "ELGRES"))
    _scan(db_session, ["ELGRES"])
    db_session.add(
        UpcomingEvent(symbol="ELGRES", kind="results", event_date=_trading_days_ahead(2), created_at=BEFORE)
    )
    db_session.flush()
    stock = _by_symbol(_run(db_session))["ELGRES"]
    assert stock.reasons == (Reason.EVENT_WINDOW,)
    assert any("avoids new trades" in d for d in stock.details)


def test_results_further_out_than_the_window_do_not_block(db_session):
    _bars(db_session, _inst(db_session, "ELGLATER"))
    _scan(db_session, ["ELGLATER"])
    db_session.add(
        UpcomingEvent(symbol="ELGLATER", kind="results", event_date=_trading_days_ahead(8), created_at=BEFORE)
    )
    db_session.flush()
    assert _by_symbol(_run(db_session))["ELGLATER"].eligible


def test_a_stock_on_the_exchanges_watch_list_is_refused(db_session):
    _bars(db_session, _inst(db_session, "ELGASM"))
    _scan(db_session, ["ELGASM"])
    db_session.add(TradingRestriction(symbol="ELGASM", kind="ASM", stage="Stage 1", as_of=DAY))
    db_session.flush()
    stock = _by_symbol(_run(db_session))["ELGASM"]
    assert stock.reasons == (Reason.EXCHANGE_WATCH_LIST,)
    assert any("ASM (Stage 1)" in d for d in stock.details)


def test_every_reason_has_plain_words():
    for reason in Reason:
        text = ue.REASON_TEXT[reason]
        assert text and text[0].isupper() and text.endswith(".") and "_" not in text


# ------------------------------------------------------------------------------- live and replay


def test_live_and_replay_give_the_same_answer_on_the_same_day(db_session):
    """With the day's snapshot recorded, a replay of that moment matches the live answer, stock by stock."""
    _bars(db_session, _inst(db_session, "ELGSAME", watch=True))
    _bars(db_session, _inst(db_session, "ELGSAMESTALE", watch=True), last_day=date(2026, 11, 18))
    _bars(db_session, _inst(db_session, "ELGSAMEASM"))
    _scan(db_session, ["ELGSAMEASM", "ELGSAMEGONE"])
    db_session.add(TradingRestriction(symbol="ELGSAMEASM", kind="GSM", stage="", as_of=DAY))
    for symbol in ("ELGSAME", "ELGSAMESTALE"):
        db_session.add(WatchlistSnapshot(snapshot_date=DAY, symbol=symbol))
    db_session.flush()

    def answer(live):
        return [
            (s.symbol, s.eligible, s.reasons, s.details)
            for s in _run(db_session, live=live).stocks
            if s.symbol.startswith("ELGSAME")
        ]

    assert answer(True) == answer(False)
    assert len(answer(True)) == 4


# ------------------------------------------------------------------------------- no look-ahead


def test_a_replay_does_not_see_prices_after_its_date(db_session):
    """Bars after as_of exist, but the replay of 20 Nov sees its own last bar as fresh."""
    _bars(db_session, _inst(db_session, "ELGPIT"), last_day=DAY)
    _scan(db_session, ["ELGPIT"])
    earlier = datetime(2026, 11, 20, 13, 0, tzinfo=UTC)  # Friday 18:30 IST
    stock = _by_symbol(_run(db_session, as_of=earlier))["ELGPIT"]
    assert stock.eligible


def test_a_replay_before_a_stocks_first_price_has_no_price(db_session):
    """Every bar is after as_of: a replay must not see any of them."""
    _bars(db_session, _inst(db_session, "ELGNEW"), last_day=DAY, n=3)  # 21, 24, 25 Nov (Mon is a trading day)
    _scan(db_session, ["ELGNEW"])
    before_listing = datetime(2026, 11, 18, 13, 0, tzinfo=UTC)
    assert _by_symbol(_run(db_session, as_of=before_listing))["ELGNEW"].reasons == (Reason.NO_PRICE,)


def test_a_price_reset_after_a_corporate_action_is_noted_but_does_not_block(db_session):
    """M13 writes a "price reset" situation on and just after the ex-date; M08 does not avoid on it."""
    _bars(db_session, _inst(db_session, "ELGRESET"))
    _scan(db_session, ["ELGRESET"])
    db_session.add(UpcomingEvent(symbol="ELGRESET", kind="corporate_action", event_date=DAY, detail="Bonus 1:1", created_at=BEFORE))
    db_session.flush()
    assert _by_symbol(_run(db_session))["ELGRESET"].eligible


def test_an_upcoming_corporate_action_puts_the_stock_in_an_event_window(db_session):
    _bars(db_session, _inst(db_session, "ELGSPLIT"))
    _scan(db_session, ["ELGSPLIT"])
    db_session.add(UpcomingEvent(symbol="ELGSPLIT", kind="corporate_action", event_date=_trading_days_ahead(2), detail="Split 1:5", created_at=BEFORE))
    db_session.flush()
    stock = _by_symbol(_run(db_session))["ELGSPLIT"]
    assert stock.reasons == (Reason.EVENT_WINDOW,)
    assert any("Split 1:5" in d and "resets the share price" in d for d in stock.details)


def test_a_replay_does_not_see_events_stored_after_it_ran(db_session):
    _bars(db_session, _inst(db_session, "ELGLATE"))
    _scan(db_session, ["ELGLATE"])
    db_session.add(
        UpcomingEvent(symbol="ELGLATE", kind="results", event_date=_trading_days_ahead(1), created_at=AFTER)
    )
    db_session.flush()
    assert _by_symbol(_run(db_session))["ELGLATE"].eligible


def test_a_replay_does_not_see_restrictions_dated_after_its_day(db_session):
    _bars(db_session, _inst(db_session, "ELGFUTASM"))
    _scan(db_session, ["ELGFUTASM"])
    db_session.add(
        TradingRestriction(symbol="ELGFUTASM", kind="ASM", stage="Stage 2", as_of=DAY + timedelta(days=1))
    )
    db_session.flush()
    assert _by_symbol(_run(db_session))["ELGFUTASM"].eligible


def test_a_replay_uses_the_watchlist_snapshot_of_its_day_not_a_later_one(db_session):
    _bars(db_session, _inst(db_session, "ELGSNAPLATER", watch=True))
    db_session.add(WatchlistSnapshot(snapshot_date=DAY + timedelta(days=1), symbol="ELGSNAPLATER"))
    db_session.flush()
    assert "ELGSNAPLATER" not in _by_symbol(_run(db_session, live=False))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="KNOWN (#464 D3, owner decision pending): DatedReader.action_days (trial-frozen) reads corporate actions "
    "with no as_of bound, so one stored after the run excuses a big price move in a replay. Fixed when D3 lands.",
)
def test_a_corporate_action_stored_after_the_run_does_not_excuse_a_price_jump(db_session):
    """A 50% one-day drop (spike, -0.3) on a zero-volume day (-0.2): unexcused, the score is 0.5, below the 0.6
    floor, so the stock is not fresh. Today the split stored AFTER the run excuses the drop (score 0.8, fresh), so
    this fails; with D3's as_of bound on action_days it passes (checked on a scratch copy of reader.py)."""
    inst = _inst(db_session, "ELGJUMP")
    _bars(db_session, inst, last_day=previous_trading_day(DAY), close=100.0)
    db_session.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=datetime(2026, 11, 25, tzinfo=IST),
            open=50,
            high=51,
            low=49,
            close=50,
            volume=0,
        )
    )
    db_session.add(
        UpcomingEvent(
            symbol="ELGJUMP", kind="corporate_action", event_date=DAY, detail="Split 1:2", created_at=AFTER
        )
    )
    _scan(db_session, ["ELGJUMP"])
    db_session.flush()
    stock = _by_symbol(_run(db_session))["ELGJUMP"]
    assert stock.reasons == (Reason.DATA_NOT_FRESH,)
    assert any("with no split or bonus on record" in d for d in stock.details), stock.details


# ------------------------------------------------------------------------------- read-only, decides nothing


def test_the_step_writes_nothing_and_decides_nothing():
    text = Path(ue.__file__).read_text(encoding="utf-8")
    for banned in (
        ".add(",
        ".commit(",
        ".flush(",
        ".delete(",
        "services.risk",
        "services.orders",
        "brokers",
        "_store",
    ):
        assert banned not in text, banned


def test_the_cli_prints_the_counts_and_each_refusal(db_session, monkeypatch, capsys):
    from swing_trade_ml import cli
    from swing_trade_ml.db import session as db_session_mod

    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(db_session_mod, "session_scope", scope)
    _inst(db_session, "ELGCLIGONE", active=False)
    _scan(db_session, ["ELGCLIGONE"])
    args = cli.build_parser().parse_args(["eligibility", "--date", "2026-11-25"])
    assert args.func is cli.cmd_eligibility
    assert cli.cmd_eligibility(args) == 0
    out = capsys.readouterr().out
    assert "eligible" in out and "ELGCLIGONE" in out and ue.REASON_TEXT[Reason.LISTING_INACTIVE] in out
    assert isinstance(args, argparse.Namespace)
