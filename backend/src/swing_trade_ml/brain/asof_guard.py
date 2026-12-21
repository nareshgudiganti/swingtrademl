# ruff: noqa: E501 (long plain-English text)
"""One rule for a past `as_of` (D7 option B, owner, 21 Dec 2026): reject an intraday past time, never move it.

A daily bar is stored for the whole day, so a replay "as of 10:00 on a past day" would read that day's final
prices (look-ahead). A past `as_of` must therefore be the end of its India-time day (`END_OF_DAY_IST`, the same 23:59 IST that
`replay_week.as_of_end_of_ist_day` uses). Still allowed: any time on today's IST date (the present), and no `as_of`
(a live run). The time is never silently replaced by a later one: it is refused with a plain message.

Pure: no database, no settings. Kept apart from `replay_week` and `queue`, which import each other.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
END_OF_DAY_IST = time(23, 59)
MESSAGE = (
    "A past as_of must be the end of its India-time day (23:59 IST); "
    "intraday past times would read that day's final prices."
)


class IntradayPastAsOfError(ValueError):
    """A past `as_of` earlier than the end of its India-time day."""

    def __init__(self) -> None:
        super().__init__(MESSAGE)


def check_past_as_of(as_of: datetime | None, now: datetime | None = None) -> datetime | None:
    """Return `as_of` (a naive time is India time) or raise `IntradayPastAsOfError`. None (live) passes."""
    if as_of is None:
        return None
    if as_of.tzinfo is None:
        as_of = as_of.replace(tzinfo=IST)
    local = as_of.astimezone(IST)
    today = (now or datetime.now(UTC)).astimezone(IST).date()
    if local.date() < today and local.time() < END_OF_DAY_IST:
        raise IntradayPastAsOfError
    return as_of


def parse_cli_as_of(text: str | None, now: datetime | None = None) -> datetime | None:
    """The CLI's `--as-of`: a date alone means the end of that IST day (as before); a time is used exactly as given
    (India time) and checked, never moved to a later one. Returns UTC, or None for live."""
    if not text:
        return None
    parsed = datetime.fromisoformat(text)
    if len(text.strip()) <= 10:  # "YYYY-MM-DD": the day, so its own close counts
        return datetime.combine(parsed.date(), END_OF_DAY_IST, tzinfo=IST).astimezone(UTC)
    return check_past_as_of(parsed, now).astimezone(UTC)
