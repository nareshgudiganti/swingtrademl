"""How my saved ideas turned out: the tracker's own plan rule (-4% stop, +8% target, day 15 of 15) read on the
stored daily closes. Records what happened and never why (#309). Fictional prices only."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from swing_trade_ml.core.market_session import is_trading_day
from swing_trade_ml.services import watchlist_tracker as wt

ADDED = date(2026, 12, 1)  # Tuesday, a trading day


def sessions(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def closes(prices: list[float], start: date = ADDED) -> list[tuple[date, float]]:
    return list(zip(sessions(start, len(prices)), prices, strict=True))


def run(prices, *, buy_price=None, last=None, skip=()):
    series = [c for i, c in enumerate(closes(prices)) if i not in skip]
    last_closed = last or series[-1][0]
    return wt.outcome(added=ADDED, buy_price=buy_price, closes=series, last_closed=last_closed)


def test_a_close_at_the_target_is_a_target_hit_on_that_day():
    out = run([100, 101, 103, 105, 108.5, 109, 110])
    assert out["outcome"] == wt.TARGET_HIT and out["day_number"] == 5
    assert out["resolved_on"] == sessions(ADDED, 5)[-1].isoformat()
    assert out["return_pct"] == pytest.approx(8.5) and out["missing_days"] == 0


def test_a_close_at_the_stop_is_a_stop_hit():
    out = run([100, 99, 95.5, 99, 106])
    assert (
        out["outcome"] == wt.STOP_HIT and out["day_number"] == 3 and out["return_pct"] == pytest.approx(-4.5)
    )


def test_the_first_level_reached_decides_it_even_if_the_other_comes_later():
    assert run([100, 108.5, 90])["outcome"] == wt.TARGET_HIT
    assert run([100, 95, 120])["outcome"] == wt.STOP_HIT


def test_day_15_closing_inside_both_levels_is_time_expired():
    prices = [100 + (i % 3) for i in range(15)]
    out = run(prices)
    assert out["outcome"] == wt.TIME_EXPIRED and out["day_number"] == 15
    assert out["resolved_on"] == sessions(ADDED, 15)[-1].isoformat()
    assert out["return_pct"] == pytest.approx((prices[-1] / 100 - 1) * 100)


def test_before_day_15_with_no_level_reached_it_is_not_finished_yet():
    out = run([100, 101, 102, 101, 100, 99])
    assert out["outcome"] == wt.PENDING and out["resolved_on"] is None and out["day_number"] == 6
    assert wt.OUTCOME_LABEL[wt.PENDING] == "Not finished yet"


def test_a_missing_price_day_before_a_level_makes_it_incomplete_not_a_guess():
    out = run([100, 101, 102, 101, 108.5], skip=(2,))
    assert out["outcome"] == wt.INCOMPLETE and out["missing_days"] == 1 and "cannot be told" in out["detail"]


def test_a_missing_price_day_inside_the_15_days_makes_time_expiry_incomplete():
    prices = [100 + (i % 3) for i in range(15)]
    out = run(prices, skip=(6,))
    assert out["outcome"] == wt.INCOMPLETE and out["missing_days"] == 1


def test_a_gap_after_the_deciding_day_does_not_change_a_recorded_hit():
    out = run([100, 101, 95.5, 99, 98], skip=(4,))
    assert out["outcome"] == wt.STOP_HIT and out["missing_days"] == 0


def test_no_prices_or_no_entry_is_incomplete():
    assert wt.outcome(added=ADDED, buy_price=None, closes=[], last_closed=ADDED)["outcome"] == wt.INCOMPLETE
    zero = wt.outcome(
        added=ADDED, buy_price=0.0, closes=closes([100, 101]), last_closed=sessions(ADDED, 2)[-1]
    )
    assert zero["outcome"] == wt.INCOMPLETE and zero["return_pct"] is None


def test_the_persons_own_buy_price_is_the_entry_when_given():
    out = run([100, 101, 90], buy_price=100.0)
    assert out["entry_source"] == "your_price" and out["outcome"] == wt.STOP_HIT and out["day_number"] == 3
    assert run([100, 101, 90])["entry_source"] == "added_close"


def test_the_rule_is_the_trackers_own_constants():
    assert (wt.STOP_PCT, wt.FULL_TARGET_PCT, wt.HORIZON_DAYS) == (-4.0, 8.0, 15)


def test_no_cause_is_ever_claimed():
    for prices in ([100, 95], [100, 109], [100] * 15, [100, 101]):
        text = str(run(prices))
        assert "because" not in text and "due to" not in text and "caused" not in text
