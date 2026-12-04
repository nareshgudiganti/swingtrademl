"""#275 verification: gaps in the tests of M01 (quality), M02 (perception), M03 (state) and the market judge.

Tests only. Each test covers something the existing M01/M02/M03/M10 tests and the drills do not.
Confirmed defects are strict xfails, each with a passing control. Nothing in production code is changed.
Written 2026-12-04 (IST); see docs/verification/275-brain-m01-m03.md.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import delete

from brain_fakes import registry
from swing_trade_ml.brain import constitution, service
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.modules.m01_quality.module import DataGateway
from swing_trade_ml.brain.modules.m01_quality.quality import IST, assess_bars, expected_bar_day
from swing_trade_ml.brain.modules.m02_perception.module import Perception
from swing_trade_ml.brain.modules.m10_market.judge import MarketInputs, judge
from swing_trade_ml.brain.reader import DatedReader
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import is_trading_day
from swing_trade_ml.db.models.brain import BrainRun, FeatureSnapshot
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.ml import market_context
from test_bad_data_drills import (  # noqa: F401 - `clean` is a fixture
    ABC_LIKED,
    XYZ_WEAK,
    DrillReader,
    _pure_classes,
    _pure_run,
    clean,
)
from test_brain_m02_module import LAST, market  # noqa: F401 - `market` is a fixture
from test_brain_m10_judge import _inputs

AS_OF = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)  # 17:30 IST on Fri 25 Sep, after the day's ingest
NAN = float("nan")


# --- A. M01 absent: no market-wide stop, but no stock can be a TRADE (constitution C5) ----------


def test_without_the_data_gateway_no_stock_can_be_a_trade_and_the_reason_says_so(clean):  # noqa: F811
    """AC-23: an unavailable data check blocks the stock. Control: with M01 present ABC is a TRADE."""
    classes = [cls for cls in _pure_classes() if cls.manifest.id != "M01"]
    ctx = _pure_run(classes=classes)
    abc = ctx.decisions["ABC"]
    assert abc.word is c.IdeaWord.WATCH and abc.downgraded_from is c.IdeaWord.TRADE
    assert abc.downgrade_reason == constitution.DATA_NOT_CHECKED
    assert ctx.quality == {}


def test_without_the_data_gateway_the_banner_is_not_forced_to_no_new_trades():
    """Pins the current design: C2 only stops the whole market when a market-wide record EXISTS and is
    unfresh (`constitution.py:_no_new_trades_reasons`). A missing M01 is handled per stock (C5) only."""
    classes = [cls for cls in _pure_classes() if cls.manifest.id != "M01"]
    ctx = _pure_run(classes=classes)
    assert ctx.quality.get("*") is None
    assert ctx.banner.mode is c.MarketMode.NORMAL


# --- B. A NaN close is not seen by M01 or by the market judge ------------------------------------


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


@pytest.mark.xfail(
    strict=False,  # fixed by PR #645 (X1-X3); non-strict so merge order is free. Remove after both merge.
    raises=AssertionError,
    reason="DEFECT: M01 scores a bar whose close is NaN as fresh with full marks "
    "(quality.py comparisons with NaN are all False), so a NaN NIFTY or stock bar passes the data check.",
)
def test_a_nan_close_on_the_newest_bar_is_not_fresh():
    bars, last = _bars(NAN)
    quality = assess_bars("X", bars, last, set())
    assert not quality.fresh


def test_control_a_crash_on_the_last_day_means_no_new_trades():
    state = judge(_inputs(breadth=0.65, last_index_move=-0.05))
    assert state.mode is c.MarketMode.NO_NEW_TRADES


@pytest.mark.xfail(
    strict=False,  # fixed by PR #645 (X1-X3); non-strict so merge order is free. Remove after both merge.
    raises=AssertionError,
    reason="DEFECT: the judge drops NaN closes (judge.py `_last`/`_day_change`), so a NaN close on the crash "
    "day hides the crash and the mode becomes bolder (NO_NEW_TRADES -> DEFENSIVE or better).",
)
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


@pytest.mark.xfail(
    strict=False,  # fixed by PR #645 (X1-X3); non-strict so merge order is free. Remove after both merge.
    raises=AssertionError,
    reason="DEFECT: a week-old India VIX reaches the market judge (reader.vix_closes) and M01 says nothing "
    "(module.py checks NIFTY, stocks and side feeds only). VIX has a vote in the market mode.",
)
def test_a_week_old_india_vix_is_reported_by_the_data_check(db_session, market):  # noqa: F811
    _drop_after(db_session, "INDIA VIX", date(2026, 9, 18))
    ctx = _m01_run(db_session)
    assert (
        ctx.quality["M02STOCK"].fresh and ctx.quality[settings.BENCHMARK_INDEX_SYMBOL].fresh
    )  # the rest is fine
    overall = ctx.quality["*"]
    assert (not overall.fresh) or any("VIX" in i for i in overall.issues)


# --- D. What is stored: brain_runs.quality, trace, feature snapshots ------------------------------


def _store_run(db, last_stock_day: date | None = None):
    if last_stock_day is not None:
        _drop_after(db, "M02STOCK", last_stock_day)
    reg = registry(DataGateway, Perception)
    _ctx, run_id = service.run_brain(db, kind="nightly", as_of=AS_OF, symbols=["M02STOCK"], registry=reg)
    return db.get(BrainRun, run_id)


def test_a_normal_run_stores_only_the_overall_quality_not_the_per_stock_record(db_session, market):  # noqa: F811
    """Pins today's storage (service.py `_quality_summary`): overall score/fresh/issues plus the NAMES of
    stale stocks. A fresh stock's own score, last bar date and issues are not stored (AC-22 needs them)."""
    run = _store_run(db_session)
    assert set(run.quality) == {"overall", "stale"}
    assert set(run.quality["overall"]) == {"score", "fresh", "issues"}
    assert run.quality["overall"]["fresh"] is True and run.quality["stale"] == []
    assert "last_bar_date" not in run.quality["overall"]
    steps = {(e["module_id"], e["status"]) for e in run.trace}
    assert ("M01", "used") in steps and ("M02", "used") in steps
    assert run.context["data_manifest"]["as_of"] == "2026-09-25"
    assert all("quality" not in k for k in run.context["data_manifest"])


def test_a_stale_stock_is_listed_by_name_but_its_reason_and_bar_date_are_not_stored(db_session, market):  # noqa: F811
    run = _store_run(db_session, last_stock_day=date(2026, 9, 21))
    assert run.quality["stale"] == ["M02STOCK"]
    assert run.quality["overall"]["fresh"] is False
    assert not any("21 Sep" in str(v) for v in run.quality.values())


def test_a_stale_stock_snapshot_keeps_its_own_old_bar_date_not_the_run_date(db_session, market):  # noqa: F811
    """M02 reads bars up to the run's `as_of`, so a stock with no 25 Sep bar is snapshotted under its real
    last bar (21 Sep). The stored row never claims today's date; M01 is what marks it unfresh."""
    _store_run(db_session, last_stock_day=date(2026, 9, 21))
    rows = db_session.query(FeatureSnapshot).filter_by(symbol="M02STOCK").all()
    assert [r.bar_date for r in rows] == [date(2026, 9, 21)]
    assert LAST not in [r.bar_date for r in rows]


# --- E. IST boundary of "which bar is expected" -------------------------------------------------


@pytest.mark.parametrize(
    ("utc_time", "expected"),
    [
        (
            datetime(2026, 9, 25, 10, 9, tzinfo=UTC),
            date(2026, 9, 24),
        ),  # 15:39 IST, one minute before the ingest
        (datetime(2026, 9, 25, 10, 10, tzinfo=UTC), date(2026, 9, 25)),  # 15:40 IST exactly
        (
            datetime(2026, 9, 24, 19, 0, tzinfo=UTC),
            date(2026, 9, 24),
        ),  # 00:30 IST on the 25th: yesterday's bar
    ],
)
def test_the_expected_bar_follows_the_ist_clock_not_utc(utc_time, expected):
    assert expected_bar_day(utc_time) == expected


# --- F. Which checks the real policy depends on (D2) -------------------------------------------


def test_market_state_unavailable_means_no_new_trades_even_with_breadth_known():
    """A4 (#261 AC-23, owner decision Q1 = A, 4 Dec 2026): the market judge is a required check, so when it
    did not answer there are no new trades, even when breadth is known and the backup would have said
    DEFENSIVE. (Before A4 a liked stock could still be a TRADE at half size here.) Missing breadth too keeps
    the backup's own reason on the banner."""
    from swing_trade_ml.brain.constitution import MARKET_JUDGE_MISSING
    from swing_trade_ml.brain.fallbacks import NO_BREADTH

    classes = [cls for cls in _pure_classes() if cls.manifest.id != "M10"]

    class WithBreadth(DrillReader):
        def breadth_series(self):
            return pd.Series([0.6, 0.6])

    ctx = _pure_run(WithBreadth(probabilities={"ABC": ABC_LIKED, "XYZ": XYZ_WEAK}), classes=classes)
    assert ctx.banner.mode is c.MarketMode.NO_NEW_TRADES
    assert ctx.banner.headline == MARKET_JUDGE_MISSING
    assert ctx.decisions["ABC"].word is c.IdeaWord.WATCH

    ctx = _pure_run(DrillReader(probabilities={"ABC": ABC_LIKED, "XYZ": XYZ_WEAK}), classes=classes)
    assert ctx.banner.mode is c.MarketMode.NO_NEW_TRADES
    assert NO_BREADTH in ctx.banner.reasons
    assert ctx.decisions["ABC"].word is c.IdeaWord.WATCH
