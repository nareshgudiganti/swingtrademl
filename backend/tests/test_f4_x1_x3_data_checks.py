"""Feature 4 (#229) defects X1-X3: a NaN close, a NaN crash day and a stale India VIX (decision files).

Ported from the strict xfails in test_verify_275_m01_m03.py, now expected to pass.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
from sqlalchemy import delete

from brain_fakes import registry
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.modules.m01_quality.module import DataGateway
from swing_trade_ml.brain.modules.m01_quality.quality import IST, assess_bars
from swing_trade_ml.brain.modules.m10_market.judge import MarketInputs, judge
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import is_trading_day
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.ml import market_context
from test_brain_m02_module import market  # noqa: F401 - `market` is a fixture
from test_brain_m10_judge import _inputs

AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)  # 17:30 IST on Fri 25 Sep, after the day's ingest
NAN = float("nan")


def _bars(last_close: float, n: int = 240) -> tuple[pd.DataFrame, date]:
    days, d = [], date(2026, 9, 25)
    while len(days) < n:
        if is_trading_day(d):
            days.append(d)
        d -= timedelta(days=1)
    days.sort()
    frame = pd.DataFrame(
        {"day": days, "open": 1000.0, "high": 1010.0, "low": 990.0, "close": 1000.0, "volume": 1e6}
    )
    frame.loc[frame.index[-1], "close"] = last_close
    return frame, days[-1]


def test_control_a_clean_last_bar_is_fresh():
    bars, last = _bars(1000.0)
    quality = assess_bars("X", bars, last, set())
    assert quality.fresh and quality.score == 1.0


def test_a_nan_close_on_the_newest_bar_is_not_fresh():
    bars, last = _bars(NAN)
    quality = assess_bars("X", bars, last, set())
    assert not quality.fresh


def test_control_a_crash_on_the_last_day_means_no_new_trades():
    state = judge(_inputs(breadth=0.65, last_index_move=-0.05))
    assert state.mode is c.MarketMode.NO_NEW_TRADES


def test_a_nan_close_on_a_crash_day_is_never_bolder_than_the_crash():
    base = _inputs(breadth=0.65, last_index_move=-0.05)
    index = base.index_close.copy()
    index.iloc[-1] = NAN
    state = judge(MarketInputs(index, base.vix_close, base.breadth, base.fii_net))
    assert state.mode is c.MarketMode.NO_NEW_TRADES


# --- C. A stale India VIX is not noticed (M01 only checks stocks, NIFTY and the side feeds) -------


def _drop_after(db, symbol: str, last_day: date) -> None:
    inst = db.query(Instrument).filter_by(tradingsymbol=symbol).one()
    cutoff = datetime.combine(last_day + timedelta(days=1), datetime.min.time(), tzinfo=IST).astimezone(UTC)
    db.execute(delete(Candle).where(Candle.instrument_id == inst.id, Candle.ts >= cutoff))
    db.commit()
    market_context.clear_cache()


def _m01_run(db):
    req = c.RunRequest(run_id="t", kind="nightly", as_of=AS_OF, universe=("M02STOCK",), live=True)
    return execute(req, DatedReader(db, as_of=AS_OF, live=True), registry(DataGateway), {})


def test_control_stale_nifty_makes_the_market_unfresh(db_session, market):  # noqa: F811
    _drop_after(db_session, settings.BENCHMARK_INDEX_SYMBOL, date(2026, 9, 18))
    overall = _m01_run(db_session).quality["*"]
    assert not overall.fresh and any("NIFTY" in i for i in overall.issues)


def test_a_week_old_india_vix_is_reported_by_the_data_check(db_session, market):  # noqa: F811
    _drop_after(db_session, "INDIA VIX", date(2026, 9, 18))
    ctx = _m01_run(db_session)
    assert (
        ctx.quality["M02STOCK"].fresh and ctx.quality[settings.BENCHMARK_INDEX_SYMBOL].fresh
    )  # the rest is fine
    overall = ctx.quality["*"]
    assert (not overall.fresh) or any("VIX" in i for i in overall.issues)


def test_x1_a_zero_or_negative_close_on_the_newest_bar_is_not_fresh():
    for bad in (0.0, -5.0):
        bars, last = _bars(bad)
        quality = assess_bars("X", bars, last, set())
        assert not quality.fresh and quality.score < 0.5
        assert any("close" in i.lower() for i in quality.issues)


def test_x1_nan_close_gives_a_plain_issue():
    bars, last = _bars(NAN)
    quality = assess_bars("X", bars, last, set())
    assert quality.score < 0.5
    assert any("close" in i.lower() for i in quality.issues)


def test_x2_a_nan_nifty_close_on_a_quiet_day_is_not_normal():
    base = _inputs(breadth=0.65, last_index_move=0.0)
    index = base.index_close.copy()
    index.iloc[-1] = NAN
    state = judge(MarketInputs(index, base.vix_close, base.breadth, base.fii_net))
    assert state.mode is c.MarketMode.NO_NEW_TRADES
    assert any("NIFTY" in r for r in state.reasons)


def test_control_x2_a_clean_day_is_unchanged():
    clean = judge(_inputs(breadth=0.65, last_index_move=0.0))
    again = judge(_inputs(breadth=0.65, last_index_move=0.0))
    assert clean.mode is again.mode and clean.mode is not c.MarketMode.NO_NEW_TRADES
    assert not any("not available for today" in r for r in clean.reasons)


def test_control_x3_a_fresh_vix_leaves_the_market_fresh(db_session, market):  # noqa: F811
    overall = _m01_run(db_session).quality["*"]
    assert overall.fresh and not any("VIX" in i for i in overall.issues)
