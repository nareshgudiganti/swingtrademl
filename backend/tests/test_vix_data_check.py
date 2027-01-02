"""India VIX has its own data check (owner decision, 22 Dec 2026).

VIX is an index: it has no trading volume, and one day's move above 20% is normal for it. So a past jump no
longer stops new trades. An old, broken or unbelievable value still does, and so does a rise above 20% on the
day itself. Stocks and NIFTY keep their own rules.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.modules.m01_quality import quality
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import is_trading_day
from swing_trade_ml.db.models.market import Candle
from test_brain_m01_module import AS_OF, FRI, _add_bars, _likes, _run, world  # noqa: F401

NAN = float("nan")


def _days(n: int, last: date = FRI) -> list[date]:
    out, d = [], last
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def _vix(
    closes: list[float] | None = None, *, n: int = 240, last: date = FRI, calm: float = 15.0
) -> pd.DataFrame:
    """`n` daily VIX bars, the newest on `last`. `closes` are the newest ones; the days before are calm."""
    closes = closes or []
    values = [calm] * (n - len(closes)) + closes
    bars = pd.DataFrame({"day": _days(n, last), "close": values})
    bars["open"], bars["high"], bars["low"], bars["volume"] = values, values, values, 0.0
    return bars


def _check(bars: pd.DataFrame):
    return quality.assess_vix(bars, FRI, as_of=AS_OF)


def _ago(value: float, days: int) -> list[float]:
    """Newest closes with `value` that many trading days ago and calm ones after it."""
    return [value] + [15.0] * days


def test_a_calm_vix_passes_without_a_remark():
    got = _check(_vix())
    assert (got.symbol, got.fresh, got.issues, got.last_bar_date) == ("INDIA VIX", True, (), "2026-09-25")
    assert got.score >= quality.QUALITY_FLOOR


@pytest.mark.parametrize("move", [1.25, 0.75, 1.45])
def test_a_big_move_on_an_earlier_day_is_normal(move):
    assert _check(_vix([15.0 * move] * 10)).fresh


@pytest.mark.parametrize(
    "rise, passes", [(0.19, True), (0.20, True), (0.21, False), (0.29, False), (0.30, False)]
)
def test_a_rise_above_20_percent_stops_new_trades_that_day_only(rise, passes):
    jumped = 15.0 * (1 + rise)
    today = _check(_vix([jumped]))
    assert today.fresh is passes
    if not passes:
        assert today.issues == (f"India VIX rose {rise:.0%} in one day.",)
        assert today.score < quality.QUALITY_FLOOR
    assert _check(_vix([jumped, jumped])).fresh  # the next day


@pytest.mark.parametrize("value, passes", [(8.0, True), (7.99, False), (100.0, True), (100.01, False)])
def test_the_believable_range_is_8_to_100(value, passes):
    assert _check(_vix(calm=value)).fresh is passes


@pytest.mark.parametrize("value", [2.0, 300.0, 0.0, -15.0, NAN, float("inf")])
@pytest.mark.parametrize("days", [0, 1, 5, 20])
def test_an_impossible_close_stops_new_trades_while_it_is_recent(value, days):
    got = _check(_vix(_ago(value, days)))
    assert not got.fresh and got.score < quality.QUALITY_FLOOR
    assert f"{_days(days + 1)[0]:%d %b}" in got.issues[0]


@pytest.mark.parametrize("value", [2.0, 300.0, 0.0, NAN])
def test_an_impossible_close_21_days_ago_no_longer_counts(value):
    assert _check(_vix(_ago(value, 21))).fresh


@pytest.mark.parametrize("newest, passes", [(12.0, True), (11.99, False)])
def test_a_close_more_than_40_percent_below_the_five_before_it_is_suspect(newest, passes):
    # the middle of 21, 20, 20, 19 and 18 is 20; today's own close is not one of the five
    assert _check(_vix([21.0, 20.0, 20.0, 19.0, 18.0, newest])).fresh is passes


def test_a_slow_fall_of_45_percent_is_caught():
    fall = [20.0, 20.0, 20.0, 16.4, 13.448, 11.027]
    got = _check(_vix(fall, calm=20.0))
    assert not got.fresh and "fell 45%" in got.issues[0]


@pytest.mark.parametrize("last", [date(2026, 9, 24), date(2026, 9, 18)])
def test_an_old_value_stops_new_trades(last):
    got = _check(_vix(last=last))
    assert not got.fresh and f"{last:%d %b %Y}" in got.issues[0]


@pytest.mark.parametrize("n, passes", [(219, False), (220, True)])
def test_the_history_must_be_long_enough(n, passes):
    assert _check(_vix(n=n)).fresh is passes


@pytest.mark.parametrize(
    "days_wrong, passes", [(1, False), (3, False), (4, False), (21, False), (23, False), (24, True)]
)
def test_a_feed_stuck_far_too_low_is_not_trusted_after_a_few_days(days_wrong, passes):
    """Once most of the last five closes are wrong they look normal, so the fall itself is remembered."""
    got = _check(_vix([12.0] * days_wrong, calm=25.0))
    assert got.fresh is passes
    if not passes:
        first = _days(days_wrong)[max(0, days_wrong - 21)]  # the earliest fall still among the last 21 closes
        assert got.issues == (f"India VIX fell 52% on {first:%d %b}, more than is believable.",)


@pytest.mark.parametrize("junk", [float("nan"), 0.0, 300.0])
@pytest.mark.parametrize("days_wrong", [16, 17, 18, 19, 20])
@pytest.mark.parametrize("junk_back", [22, 23, 25])
def test_an_old_bad_value_does_not_hide_a_fall(junk, days_wrong, junk_back):
    """A bad value just outside the last 21 closes is not reported, and must not switch the fall check off."""
    bars = _vix([12.0] * days_wrong, calm=25.0)
    bars.loc[bars.index[-junk_back], "close"] = junk
    got = _check(bars)
    assert not got.fresh and got.issues[0].startswith("India VIX fell 52%")


@pytest.mark.parametrize("high, low", [(14.0, 16.0), (14.0, 13.0), (17.0, 16.0)])
def test_high_low_and_close_must_fit(high, low):
    bars = _vix()
    bars.loc[bars.index[-3], ["high", "low"]] = [high, low]
    assert not _check(bars).fresh


def test_a_gap_alone_does_not_stop_new_trades():
    bars = _vix(n=250)
    assert _check(bars.drop(bars.index[-20:-12]).reset_index(drop=True)).fresh


def test_no_vix_data_is_never_called_good():
    assert not _check(_vix().iloc[0:0]).fresh


def test_the_reason_shown_is_true_for_a_real_jump():
    benchmark = c.DataQuality(symbol="NIFTY", score=1.0, fresh=True)
    stock = c.DataQuality(symbol="X", score=1.0, fresh=True)
    got = quality.summarise([stock], benchmark, {}, _check(_vix([19.0])))
    assert not got.fresh
    assert got.issues == ("The India VIX check stops new trades today (India VIX rose 27% in one day)",)


# ── a full Brain run ─────────────────────────────────────────────────────────────────────────────────────


def _store_vix(db, recent: list[float], last: date = FRI):
    """240 stored calm bars with no volume, the newest closes replaced by `recent`."""
    inst = _add_bars(db, "INDIA VIX", 994050, last, close=15.0)
    bars = db.query(Candle).filter_by(instrument_id=inst.id).order_by(Candle.ts).all()
    for bar in bars:
        bar.volume = 0
    for bar, value in zip(bars[-len(recent) :], recent, strict=True):
        bar.open = bar.high = bar.low = bar.close = value
    db.commit()


@pytest.fixture()
def liked(world, monkeypatch):  # noqa: F811
    from brain_fakes import name_the_scoring_model

    name_the_scoring_model(monkeypatch)
    _add_bars(world, "VIXSTOCK", 994051, FRI)
    world.commit()
    return world


def test_a_jump_ten_days_ago_leaves_an_approved_stock_a_trade(liked):
    _store_vix(liked, [19.0] * 10)
    run = _run(liked, "VIXSTOCK")
    assert run.quality["*"].fresh and not any("VIX" in i for i in run.quality["*"].issues)
    assert run.decisions["VIXSTOCK"].word is c.IdeaWord.TRADE


@pytest.mark.parametrize("recent", [[19.0], [300.0, 15.0], [20.0, 20.0, 20.0, 16.4, 13.448, 11.027]])
def test_a_suspect_vix_stops_new_trades_and_is_named(liked, recent):
    _store_vix(liked, recent)
    run = _run(liked, "VIXSTOCK")
    assert not run.quality["*"].fresh and any("India VIX" in i for i in run.quality["*"].issues)
    assert run.decisions["VIXSTOCK"].word is c.IdeaWord.WATCH


def test_a_value_from_after_the_run_is_not_used(liked):
    _store_vix(liked, [15.0, 300.0], last=date(2026, 9, 28))  # Monday's value, seen by Friday's run
    assert _run(liked, "VIXSTOCK").quality["*"].fresh


def test_nifty_keeps_the_rules_for_a_stock(liked):
    """The same jump and the same missing volume still count against NIFTY."""
    from swing_trade_ml.db.models.market import Instrument

    nifty = liked.query(Instrument).filter_by(tradingsymbol=settings.BENCHMARK_INDEX_SYMBOL).one()
    for bar in liked.query(Candle).filter_by(instrument_id=nifty.id).order_by(Candle.ts.desc()).limit(10):
        bar.open = bar.high = bar.low = bar.close = float(bar.close) * 1.25
        bar.volume = 0
    liked.commit()
    assert not _run(liked, "VIXSTOCK").quality["*"].fresh
