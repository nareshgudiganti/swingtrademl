"""The app's one answer to "are this stock's daily prices up to date?" (#353, #316; Feature 3 G8/G9).

Two dates, kept apart on purpose:
- the **expected session**: the newest exchange session whose trading has ended (the 15:30 IST close has
  passed). That is an exchange fact from the NSE calendar, not a claim about the data provider.
- the **latest available** completed bar: the newest session we actually have on file.

When they differ, the bar is not called stale straight away. No provider publication time is assumed
(Kite promises none, and when our 15:40 download first sees a day's bar is still being measured; see
`services/admin_candle_log.arrival_timing`). A missing bar is **awaiting** until it is due, and **stale**
once it is due: a bar is due by the next session's open, when the next decisions need it. That deadline
comes from the exchange calendar too, and is the same rule the admin "late candle" list uses.

Statuses: current, awaiting, stale, missing (no bars at all), incomplete (the newest bar is from a session
still trading, or its prices are broken). An unlisted closure (not in the holiday list) makes every stock
miss the same day; each stock stays stale (caution) and `coverage` names the pattern.

Pure functions over dates, so every rule is tested exactly. Display and status paths use this. The v1
scan and the 15:40 `market_session.last_closed_trading_day` users are sealed-trial paths and do not use it
until the owner approves that change. Brain M01 uses it (`due_session`, at the run's as_of) so an awaiting
bar is not "behind", except when the whole market lacks the expected bar (then the strict rule applies).
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from swing_trade_ml.core import market_session as ms
from swing_trade_ml.core.config import settings


class BarStatus(StrEnum):
    CURRENT = "current"
    AWAITING = "awaiting"
    STALE = "stale"
    MISSING = "missing"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True)
class Bar:
    day: date
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None


def expected_session(now: datetime) -> date:
    """The newest session whose trading has ended: today once it has closed, else the trading day before."""
    local = now.astimezone(ms.IST)
    today = local.date()
    if ms.is_trading_day(today) and local.time() >= settings.market_close:
        return today
    return ms.previous_trading_day(today)


def bar_due_by(day: date) -> datetime:
    """When the bar for `day` must be on file: the next trading session's open, IST."""
    return datetime.combine(ms.next_trading_day(day), settings.market_open, tzinfo=ms.IST)


def due_session(now: datetime) -> date:
    """The newest session whose bar is already overdue at `now`."""
    local = now.astimezone(ms.IST)
    today = local.date()
    last_open = (
        today
        if ms.is_trading_day(today) and local.time() >= settings.market_open
        else ms.previous_trading_day(today)
    )
    return ms.previous_trading_day(last_open)


def _missing(v: float | None) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def bar_problems(bar: Bar) -> list[str]:
    """Plain reasons a stored bar cannot be used as a finished day's prices; empty when it is fine."""
    problems: list[str] = []
    prices = {"open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close}
    for name, v in prices.items():
        if _missing(v):
            problems.append(f"{name} is missing")
        elif v <= 0:
            problems.append(f"{name} is zero or negative")
    if _missing(bar.volume):
        problems.append("volume is missing")
    elif bar.volume < 0:
        problems.append("volume is negative")
    if problems:
        return problems
    if bar.high < bar.low:
        problems.append("high is below the low")
    else:
        for name in ("open", "close"):
            if not bar.low <= prices[name] <= bar.high:
                problems.append(f"{name} is outside the day's range")
    return problems


def _d(day: date) -> str:
    return f"{day:%d %b}"


@dataclass(frozen=True)
class BarFreshness:
    status: BarStatus
    expected_session: date
    latest_available: date | None
    due_session: date
    sessions_behind: int | None
    reason: str
    calendar_warning: str | None = None

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "expected_session": self.expected_session.isoformat(),
            "latest_available": self.latest_available.isoformat() if self.latest_available else None,
            "due_session": self.due_session.isoformat(),
            "sessions_behind": self.sessions_behind,
            "reason": self.reason,
        }


def assess(latest_day: date | None, now: datetime, *, problems: Sequence[str] = ()) -> BarFreshness:
    """Classify a stock (or the whole store) by its newest stored daily bar.

    `problems`: `bar_problems` of that newest bar, when the caller has its prices."""
    expected, due = expected_session(now), due_session(now)
    warning = ms.calendar_warning(now.astimezone(ms.IST).date())

    def result(status: BarStatus, behind: int | None, reason: str) -> BarFreshness:
        return BarFreshness(status, expected, latest_day, due, behind, reason, warning)

    if latest_day is None:
        return result(BarStatus.MISSING, None, "No price data on file.")
    today = now.astimezone(ms.IST).date()
    if latest_day > expected and latest_day == today and ms.is_trading_day(today):
        return result(
            BarStatus.INCOMPLETE,
            0,
            f"The newest bar ({_d(latest_day)}) is from a session still trading, "
            "not a finished day's prices.",
        )
    # Newer than expected but not today's forming bar: a special session on a day the calendar lists as closed
    # (e.g. a Muhurat session on a Sunday). It is a finished day.
    behind = 0 if latest_day >= expected else ms.trading_days_between(latest_day, expected)
    if problems:
        return result(
            BarStatus.INCOMPLETE, behind, f"The {_d(latest_day)} bar is incomplete: {', '.join(problems)}."
        )
    if behind == 0:
        return result(BarStatus.CURRENT, 0, f"Up to date: prices to the {_d(latest_day)} close.")
    if latest_day >= due:
        return result(
            BarStatus.AWAITING,
            behind,
            f"The {_d(expected)} closing prices have not arrived yet; showing the {_d(latest_day)} close.",
        )
    days = "trading day" if behind == 1 else "trading days"
    return result(
        BarStatus.STALE,
        behind,
        f"Out of date: the newest prices are from the {_d(latest_day)} close, {behind} {days} behind.",
    )


@dataclass(frozen=True)
class Coverage:
    counts: dict[str, int]
    market_wide_gap: date | None
    note: str | None
    results: dict[Hashable, BarFreshness] = field(repr=False)


def coverage(
    latest_by_symbol: Mapping[Hashable, date | None],
    now: datetime,
    *,
    problems: Mapping[Hashable, Sequence[str]] | None = None,
) -> Coverage:
    """Every stock's status, the counts, and a market-wide gap: no stock has the newest overdue session.

    Keys are the caller's (a symbol, an instrument id); `problems` holds each newest bar's `bar_problems`."""
    problems = problems or {}
    results = {key: assess(day, now, problems=problems.get(key, ())) for key, day in latest_by_symbol.items()}
    counts = {s.value: 0 for s in BarStatus}
    for r in results.values():
        counts[r.status.value] += 1
    due = due_session(now)
    have = [d for d in latest_by_symbol.values() if d is not None]
    gap = due if have and all(d < due for d in have) else None
    note = (
        f"No stock has prices for {_d(gap)}. That usually means an unlisted market closure or a data "
        "provider outage, not a problem with single stocks. Check before acting on it."
        if gap
        else None
    )
    return Coverage(counts=counts, market_wide_gap=gap, note=note, results=results)
