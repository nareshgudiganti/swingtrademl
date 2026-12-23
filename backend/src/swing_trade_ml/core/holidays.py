"""NSE equity-segment trading holidays.

Compiled from public NSE holiday calendars as of 2026-08-05 — not the
official circular. NSE typically finalises the *next* calendar year's
holidays only a few months ahead, and lunar-calendar festival dates
(Shivaratri, Ramzan Eid, etc.) shift every year, so this list needs a
fresh check against https://www.nseindia.com/resources/exchange-communication-holidays
at the start of each year. Missing or wrong dates fail safe — the same way
this always behaved before this module existed: a scan on an unlisted
holiday just finds no new candle and produces nothing, it does not place a
bad trade.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

NSE_HOLIDAYS: dict[int, set[date]] = {
    2025: {
        date(2025, 2, 26),  # Mahashivratri
        date(2025, 3, 14),  # Holi
        date(2025, 3, 31),  # Eid-Ul-Fitr (Ramzan Id)
        date(2025, 4, 10),  # Shri Mahavir Jayanti
        date(2025, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti
        date(2025, 4, 18),  # Good Friday
        date(2025, 5, 1),  # Maharashtra Day
        date(2025, 8, 15),  # Independence Day
        date(2025, 8, 27),  # Ganesh Chaturthi
        date(2025, 10, 2),  # Mahatma Gandhi Jayanti / Dussehra
        date(2025, 10, 21),  # Diwali Laxmi Pujan
        date(2025, 10, 22),  # Diwali Balipratipada
        date(2025, 11, 5),  # Prakash Gurpurb Sri Guru Nanak Dev
        date(2025, 12, 25),  # Christmas
    },
    2026: {
        date(2026, 1, 26),  # Republic Day
        date(2026, 3, 3),  # Holi
        date(2026, 3, 26),  # Shri Ram Navami
        date(2026, 3, 31),  # Shri Mahavir Jayanti
        date(2026, 4, 3),  # Good Friday
        date(2026, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti
        date(2026, 5, 1),  # Maharashtra Day
        date(2026, 5, 28),  # Bakri Id
        date(2026, 6, 26),  # Muharram
        date(2026, 8, 15),  # Independence Day
        date(2026, 9, 14),  # Ganesh Chaturthi
        date(2026, 10, 2),  # Mahatma Gandhi Jayanti
        date(2026, 10, 20),  # Dussehra
        date(2026, 11, 10),  # Diwali Balipratipada
        date(2026, 11, 24),  # Prakash Gurpurb Sri Guru Nanak Dev
        date(2026, 12, 25),  # Christmas
    },
    # Provisional — verify against NSE's annual circular when published
    # (https://www.nseindia.com/resources/exchange-communication-holidays).
    # Lunar festival dates shift; weekend closures are omitted here (NSE is
    # already shut Sat/Sun).
    2027: {
        date(2027, 1, 26),  # Republic Day
        date(2027, 3, 6),  # Maha Shivaratri (provisional)
        date(2027, 3, 10),  # Id-ul-Fitr (provisional)
        date(2027, 3, 22),  # Holi (provisional)
        date(2027, 3, 26),  # Good Friday
        date(2027, 4, 14),  # Dr. Baba Saheb Ambedkar Jayanti
        date(2027, 4, 15),  # Shri Ram Navami (provisional)
        date(2027, 4, 19),  # Shri Mahavir Jayanti (provisional)
        date(2027, 5, 1),  # Maharashtra Day
        date(2027, 5, 17),  # Bakri Id (provisional)
        date(2027, 6, 15),  # Muharram (provisional)
        date(2027, 9, 4),  # Ganesh Chaturthi (provisional)
        date(2027, 10, 9),  # Dussehra (provisional)
        date(2027, 10, 29),  # Diwali Laxmi Pujan (provisional; Muhurat session separate)
        date(2027, 11, 14),  # Prakash Gurpurb Sri Guru Nanak Dev (provisional)
        date(2027, 12, 25),  # Christmas
    },
}


# --- Which years have been checked, and against what (V2-M01-T08, owner-approved 21 Dec 2026) ---
# A status per year, so nobody has to guess how far a list can be trusted. It changes no date and no behaviour
# of `is_trading_holiday`; `core.market_session.calendar_warning` reads it.
#   confirmed   checked against NSE's official circular on `checked_on` (`source` names the circular)
#   provisional compiled ahead of NSE's circular; some dates may move (festival dates follow the moon)
#   unverified  typed from public calendars, never compared with NSE's circular; used as it always has been
CONFIRMED = "confirmed"
PROVISIONAL = "provisional"
UNVERIFIED = "unverified"
STATUSES = (CONFIRMED, PROVISIONAL, UNVERIFIED)


@dataclass(frozen=True)
class CalendarYear:
    status: str
    source: str  # where the dates came from (name the NSE circular number and date once it is confirmed)
    version: str  # which revision of the list this is
    checked_on: date | None  # the day it was compared with NSE's circular; None until then


_PUBLIC = "public holiday calendars, not the official NSE circular (file header)"
CALENDAR_YEARS: dict[int, CalendarYear] = {
    2025: CalendarYear(UNVERIFIED, _PUBLIC, "2026-08-05", None),
    2026: CalendarYear(UNVERIFIED, _PUBLIC, "2026-08-05", None),
    2027: CalendarYear(PROVISIONAL, _PUBLIC + "; 7 weekday dates provisional", "2026-08-05", None),
}


def year_status(year: int) -> str | None:
    """The year's status, or None for a year with no list at all."""
    record = CALENDAR_YEARS.get(year)
    return record.status if record else None


def started_provisional_years(today: date) -> list[int]:
    """Years that have already started (on or before `today`) but are still provisional: the list should
    have been confirmed by then. Pure, so a test can pin the rule at a fixed date (no wall clock)."""
    return sorted(y for y, r in CALENDAR_YEARS.items() if y <= today.year and r.status == PROVISIONAL)


def is_trading_holiday(d: date) -> bool:
    """True on a known NSE equity holiday. Unknown years (not yet compiled
    above) always return False rather than raise — an un-modelled holiday
    degrades to "scan finds nothing new," never to an error."""
    return d in NSE_HOLIDAYS.get(d.year, set())
