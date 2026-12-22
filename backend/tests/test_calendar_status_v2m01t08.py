# ruff: noqa: E501 (plain-English test text)
"""V2-M01-T08 calendar slice (owner-approved 21 Dec 2026): a status record for each holiday year, a warning for a
provisional year, and tripwire tests. NO holiday date is changed here; the NSE hand check is still pending.

Tests T1 to T3 and T9 of the audit's boundary test plan (docs/ai/v2-tracker/audits/V2-M01-T08.md section 4).
"""

from __future__ import annotations

from datetime import date, timedelta

from swing_trade_ml.brain.replay_week import is_ist_trading_day
from swing_trade_ml.core import holidays as cal
from swing_trade_ml.core import market_session as ms
from swing_trade_ml.services import market_feeds
from swing_trade_ml.services.experiments import rules as exp_rules

# The weekend entries that exist today (no effect on trading days; typed with the public calendars). Pinned so a NEW
# unexpected weekend date fails; the owner's NSE-checked update changes this set in the same pull request.
KNOWN_WEEKEND_DATES = {
    date(2026, 8, 15),
    date(2027, 3, 6),
    date(2027, 5, 1),
    date(2027, 9, 4),
    date(2027, 10, 9),
    date(2027, 11, 14),
    date(2027, 12, 25),
}


# --- the status record -------------------------------------------------------------------------------
def test_every_holiday_year_has_a_status_record_and_nothing_else_does():
    assert set(cal.CALENDAR_YEARS) == set(cal.NSE_HOLIDAYS)


def test_each_record_names_its_source_version_and_status():
    for year, rec in cal.CALENDAR_YEARS.items():
        assert rec.status in cal.STATUSES, year
        assert rec.source.strip() and rec.version.strip(), year
        if rec.status == cal.CONFIRMED:  # confirmed means someone checked it, and when
            assert rec.checked_on is not None, year


def test_2027_reads_provisional_and_nothing_is_claimed_confirmed():
    assert cal.year_status(2027) == cal.PROVISIONAL
    assert cal.CALENDAR_YEARS[2027].checked_on is None
    assert all(
        r.status != cal.CONFIRMED for r in cal.CALENDAR_YEARS.values()
    )  # no NSE check has happened yet


def test_an_unlisted_year_has_no_status():
    assert cal.year_status(2099) is None


# --- T1: list integrity ------------------------------------------------------------------------------
def test_every_date_is_in_its_own_year_and_each_year_is_a_set_of_dates():
    for year, days in cal.NSE_HOLIDAYS.items():
        assert days and all(isinstance(d, date) and d.year == year for d in days), year


def test_weekend_dates_are_only_the_known_ones():
    weekend = {d for days in cal.NSE_HOLIDAYS.values() for d in days if d.weekday() >= 5}
    assert weekend == KNOWN_WEEKEND_DATES


def test_the_2027_list_still_has_ten_weekday_holidays_and_these_dates_are_unchanged():
    weekdays = sorted(d for d in cal.NSE_HOLIDAYS[2027] if d.weekday() < 5)
    assert len(weekdays) == 10
    assert (
        weekdays[0] == date(2027, 1, 26) and date(2027, 6, 15) in weekdays
    )  # no date was changed by this slice


# --- T2: a started year must not be provisional ---------------------------------------------------------
def test_a_year_that_has_started_is_never_still_provisional():
    """A tripwire (audit T2): from 1 Jan of a year its list must be checked against NSE, not left provisional."""
    this_year = date.today().year
    stuck = [y for y, r in cal.CALENDAR_YEARS.items() if y <= this_year and r.status == cal.PROVISIONAL]
    assert not stuck, (
        f"Holiday list(s) {stuck} started but are still provisional: check them against NSE's circular."
    )


# --- T3: a provisional year warns ----------------------------------------------------------------------
def test_a_provisional_next_year_warns_from_1_november():
    assert ms.calendar_warning(date(2026, 10, 31)) is None  # before the warning date: quiet, as before
    text = ms.calendar_warning(date(2026, 11, 1))
    assert text and "2027" in text and "provisional" in text.lower()
    assert ms.calendar_warning(date(2026, 12, 21)) == text


def test_a_provisional_current_year_warns_all_year(monkeypatch):
    monkeypatch.setitem(cal.CALENDAR_YEARS, 2026, cal.CalendarYear(cal.PROVISIONAL, "test", "t", None))
    assert "2026" in ms.calendar_warning(date(2026, 3, 3))


def test_a_confirmed_year_does_not_warn(monkeypatch):
    for year in (2026, 2027):
        monkeypatch.setitem(
            cal.CALENDAR_YEARS, year, cal.CalendarYear(cal.CONFIRMED, "NSE circular", "t", date(2026, 12, 22))
        )
    assert ms.calendar_warning(date(2026, 12, 21)) is None


def test_a_missing_year_still_reports_missing_first(monkeypatch):
    monkeypatch.setattr(ms, "NSE_HOLIDAYS", {2026: set()})
    assert "not added yet" in ms.calendar_warning(date(2026, 12, 21))


def test_the_status_page_warns_for_a_provisional_year():
    assert "provisional" in ms.calendar_warning(date(2026, 12, 21)).lower()


# --- T9: the copies of the rule agree with the one clock ----------------------------------------------------
def _days(start=date(2025, 1, 1), end=date(2027, 12, 31)):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def test_the_replay_week_copy_agrees_with_the_clock_on_every_day_2025_to_2027():
    assert [d for d in _days() if is_ist_trading_day(d) != ms.is_trading_day(d)] == []


def test_the_experiments_wrapper_agrees_with_the_clock_in_every_listed_year():
    assert [d for d in _days() if exp_rules.is_trading_day(d) != ms.is_trading_day(d)] == []


def test_the_experiments_wrapper_refuses_an_unlisted_year_where_the_clock_does_not():
    import pytest

    assert ms.is_trading_day(date(2028, 1, 3)) is True  # the clock fails open (weekday counts)
    with pytest.raises(exp_rules.CalendarMissingError):
        exp_rules.is_trading_day(date(2028, 1, 3))


def test_the_market_feeds_copy_agrees_with_the_clock():
    for today in (date(2026, 12, 21), date(2027, 1, 27), date(2027, 4, 20), date(2027, 11, 1)):
        expected = [d for d in (today - timedelta(days=i) for i in range(400)) if ms.is_trading_day(d)]
        assert market_feeds._weekdays_back(today, 400) == expected
