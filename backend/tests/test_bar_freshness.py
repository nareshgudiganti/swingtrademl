"""One freshness contract for daily price bars (#353, #316, Feature 3 #228 G8/G9).

Calendar used below (IST): Fri 27 Nov, Sat 28, Sun 29, Mon 30 Nov, Tue 1 Dec 2026 are ordinary;
Tue 24 Nov 2026 is a listed NSE holiday between trading days Mon 23 and Wed 25 Nov.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from swing_trade_ml.core import bar_freshness as bf
from swing_trade_ml.core.bar_freshness import Bar, BarStatus

IST = ZoneInfo("Asia/Kolkata")


def at(y, m, d, hh, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=IST)


# ---------------------------------------------------------------- calendar answers (exchange facts only)


def test_expected_session_is_today_only_once_the_exchange_has_closed():
    assert bf.expected_session(at(2026, 12, 1, 15, 29)) == date(2026, 11, 30)
    assert bf.expected_session(at(2026, 12, 1, 15, 30)) == date(2026, 12, 1)
    assert bf.expected_session(at(2026, 12, 1, 16, 0)) == date(2026, 12, 1)


def test_expected_session_skips_weekends_and_listed_holidays():
    assert bf.expected_session(at(2026, 11, 29, 12)) == date(2026, 11, 27)  # Sunday -> Friday
    assert bf.expected_session(at(2026, 11, 24, 18)) == date(2026, 11, 23)  # holiday -> Monday


def test_a_bar_is_due_by_the_next_sessions_open():
    assert bf.bar_due_by(date(2026, 11, 27)) == at(2026, 11, 30, 9, 15)  # Friday's bar: Monday's open
    assert bf.bar_due_by(date(2026, 11, 23)) == at(2026, 11, 25, 9, 15)  # skips the Tuesday holiday


def test_due_session_is_the_newest_session_whose_bar_is_overdue():
    assert bf.due_session(at(2026, 12, 1, 9, 14)) == date(2026, 11, 27)  # Monday's bar not due until 9:15
    assert bf.due_session(at(2026, 12, 1, 9, 15)) == date(2026, 11, 30)
    assert bf.due_session(at(2026, 11, 28, 12)) == date(2026, 11, 26)  # Saturday: Friday's is due Monday


# ---------------------------------------------------------------- one stock


def test_no_bars_is_missing():
    r = bf.assess(None, at(2026, 12, 1, 16))
    assert r.status is BarStatus.MISSING and r.latest_available is None and r.sessions_behind is None
    assert "No price data" in r.reason


def test_the_expected_sessions_bar_is_current():
    r = bf.assess(date(2026, 12, 1), at(2026, 12, 1, 16))
    assert r.status is BarStatus.CURRENT and r.sessions_behind == 0


def test_after_the_close_the_days_bar_is_awaited_not_stale():
    """No publication time is assumed: until the next open, the missing bar is 'awaiting', not stale."""
    r = bf.assess(date(2026, 11, 30), at(2026, 12, 1, 16))
    assert r.status is BarStatus.AWAITING
    assert r.expected_session == date(2026, 12, 1) and r.latest_available == date(2026, 11, 30)
    assert r.sessions_behind == 1
    assert "01 Dec" in r.reason and "not arrived yet" in r.reason


def test_the_same_bar_becomes_stale_at_the_next_open():
    r = bf.assess(date(2026, 11, 27), at(2026, 12, 1, 9, 15))
    assert r.status is BarStatus.STALE and r.sessions_behind == 1
    assert "27 Nov" in r.reason


def test_weekends_and_holidays_do_not_count_as_missed_sessions():
    assert bf.assess(date(2026, 11, 27), at(2026, 11, 29, 20)).status is BarStatus.CURRENT
    assert bf.assess(date(2026, 11, 23), at(2026, 11, 25, 9, 0)).status is BarStatus.CURRENT


def test_several_sessions_behind_is_stale_with_the_count():
    r = bf.assess(date(2026, 11, 25), at(2026, 12, 1, 16))
    assert r.status is BarStatus.STALE and r.sessions_behind == 4


def test_a_bar_from_a_session_still_open_is_incomplete():
    r = bf.assess(date(2026, 12, 1), at(2026, 12, 1, 11))
    assert r.status is BarStatus.INCOMPLETE and "still trading" in r.reason


def test_a_bar_with_broken_prices_is_incomplete():
    bad = Bar(day=date(2026, 12, 1), open=100, high=99, low=101, close=100, volume=10)
    r = bf.assess(bad.day, at(2026, 12, 1, 16), problems=bf.bar_problems(bad))
    assert r.status is BarStatus.INCOMPLETE and "high is below the low" in r.reason


def test_bar_problems_spots_missing_and_impossible_values():
    assert bf.bar_problems(Bar(date(2026, 12, 1), 100, 105, 99, 104, 1000)) == []
    assert (
        bf.bar_problems(Bar(date(2026, 12, 1), 100, 105, 99, 104, 0)) == []
    )  # no trades is a fact, not a gap
    assert "close is missing" in bf.bar_problems(Bar(date(2026, 12, 1), 100, 105, 99, None, 1000))
    assert "close is missing" in bf.bar_problems(Bar(date(2026, 12, 1), 100, 105, 99, float("nan"), 1000))
    assert "open is zero or negative" in bf.bar_problems(Bar(date(2026, 12, 1), 0, 105, 99, 104, 1000))
    assert "close is outside the day's range" in bf.bar_problems(
        Bar(date(2026, 12, 1), 100, 105, 99, 110, 1000)
    )
    assert "volume is missing" in bf.bar_problems(Bar(date(2026, 12, 1), 100, 105, 99, 104, None))


def test_to_dict_is_plain_json():
    d = bf.assess(date(2026, 11, 30), at(2026, 12, 1, 16)).to_dict()
    assert d == {
        "status": "awaiting",
        "expected_session": "2026-12-01",
        "latest_available": "2026-11-30",
        "due_session": "2026-11-30",
        "sessions_behind": 1,
        "reason": d["reason"],
    }


# ---------------------------------------------------------------- many stocks


def test_coverage_counts_each_status():
    now = at(2026, 12, 1, 16)
    cov = bf.coverage(
        {"A": date(2026, 12, 1), "B": date(2026, 11, 30), "C": date(2026, 11, 20), "D": None}, now
    )
    assert cov.counts == {"current": 1, "awaiting": 1, "stale": 1, "missing": 1, "incomplete": 0}
    assert cov.market_wide_gap is None


def test_no_stock_having_an_overdue_session_is_flagged_as_a_possible_unlisted_closure():
    """An unexpected closure is not in the holiday list: every stock then misses the same day.
    Each stock stays stale (caution); the summary says what that pattern usually means."""
    now = at(2026, 12, 1, 10)  # Monday 30 Nov is overdue
    cov = bf.coverage({"A": date(2026, 11, 27), "B": date(2026, 11, 27), "C": date(2026, 11, 27)}, now)
    assert cov.counts["stale"] == 3
    assert cov.market_wide_gap == date(2026, 11, 30)
    assert "unlisted market closure" in cov.note


def test_one_stock_with_the_overdue_session_means_no_market_wide_gap():
    now = at(2026, 12, 1, 10)
    cov = bf.coverage({"A": date(2026, 11, 30), "B": date(2026, 11, 27)}, now)
    assert cov.market_wide_gap is None


def test_a_missing_holiday_list_is_carried_as_a_warning():
    r = bf.assess(date(2031, 1, 6), datetime(2031, 1, 6, 16, tzinfo=IST))
    assert r.calendar_warning and "2031" in r.calendar_warning


def test_a_bar_from_a_special_weekend_session_is_a_finished_day_not_incomplete():
    """A bar dated a day the calendar lists as closed (e.g. a Muhurat session on a Sunday) is finished."""
    r = bf.assess(date(2026, 11, 29), at(2026, 11, 30, 8, 0))  # Sunday bar, seen Monday before the open
    assert r.status is BarStatus.CURRENT
