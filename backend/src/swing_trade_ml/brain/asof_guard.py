# ruff: noqa: E501 (long plain-English text)
"""One rule for a past `as_of` (D7 option B, owner, 21 Dec 2026): reject an intraday past time, never move it.

A daily bar is stored for the whole day, so a replay "as of 10:00 on a past day" would read that day's final
prices (look-ahead). A past `as_of` must therefore be the end of its India-time day (`END_OF_DAY_IST`, the same 23:59 IST that
`replay_week.as_of_end_of_ist_day` uses). Still allowed: a time that is now or in the future (within `PRESENT_TOLERANCE` of the clock), and no
`as_of` (a live run). Today's earlier hours are past too: at 18:00 IST, 10:00 today would read today's final bar. The time is never silently replaced by a later one: it is refused with a plain message.

Pure: no database, no settings. Kept apart from `replay_week` and `queue`, which import each other.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
END_OF_DAY_IST = time(23, 59)
# "Now" is not a past time: an as_of up to this much older than the server's clock is the present. Five minutes
# covers a client's clock skew and the time a request takes, and is far too short to matter for the leak (today's
# daily bar is final only from 15:40 IST, so a 5-minute-old time can read a bar that arrived within those 5 minutes).
# A queued run keeps its stored as_of and is never re-checked when the worker picks it up, so a queue delay is safe.
PRESENT_TOLERANCE = timedelta(minutes=5)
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
    now = now or datetime.now(UTC)
    # Past means older than `now` (by more than the tolerance), not merely an earlier date: at 18:00 IST an as_of of
    # 10:00 the same day is past and would read today's final bar. A present or future time passes.
    if as_of < now - PRESENT_TOLERANCE and local.time() < END_OF_DAY_IST:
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
