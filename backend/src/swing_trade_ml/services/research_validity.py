# ruff: noqa: E501 (plain-English text)
"""Which historical sessions may count as validated research (V2-M01-T07 decision D2, owner, 24 Dec 2026).

"Validated research means historical runs used for quantitative evaluation or presented as verified historical
evidence. Require same-session universe coverage. Missing or stale snapshots are diagnostic-only and must not
count as validated research. Do not change live scanning behaviour."

A session is validated only when BOTH parts of the universe were recorded for that exact day: the watchlist
snapshot and the dated strategy-symbol record (which must also have been written on that day). Anything older
(carried forward), missing or written later is diagnostic only. The strategy record has no backfill, so a day
before it started can never be validated.

The stocks count too: a run is validated only when it looked at exactly that day's recorded list. A run over
hand-picked stocks, or a tool that uses today's watchlist, is diagnostic only whatever was recorded.

Only for reports over historical runs. Live scans and live runs never ask. Only SELECTs run.
Limit: watchlist snapshots carry no write time, so a rewrite later on the same day cannot be seen.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session as clock
from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.db.models.market import Instrument, WatchlistSnapshot
from swing_trade_ml.db.models.strategy_symbols import StrategySymbolSnapshot

VALIDATED = "validated"
DIAGNOSTIC_ONLY = "diagnostic_only"
MAX_LISTED_DAYS = 10  # a whole-run label over a longer history names the range, not every day
RULE = (
    "Validated research needs the watchlist snapshot and the strategy list recorded on that same session, "
    "and must look at exactly those stocks. "
    "Days before the strategy record started can never be validated."
)
# Why a tool's stocks are not each day's recorded list. Passed as `stocks`, it makes every day diagnostic only.
HAND_PICKED = "The stocks were picked by hand, not taken from that day's recorded list."
TODAYS_WATCHLIST = "The stocks are today's watchlist, not that day's recorded list."
UNKNOWN_STOCKS = "It is not known whether the stocks were that day's recorded list."

#: What a report says about its stocks: a reason above, or the stocks it looked at on each day (checked against
#: the recorded list), or None for a tool that reads each day's recorded list itself (`brain_universe(as_of=)`).
Stocks = str | Mapping[date, Iterable[str]] | None


@dataclass(frozen=True)
class ResearchValidity:
    day: date
    reasons: tuple[str, ...]  # empty when validated
    inactive: int = 0  # recorded stocks not looked at and not active today: said, never held against the run

    @property
    def validated(self) -> bool:
        return not self.reasons

    @property
    def status(self) -> str:
        return VALIDATED if self.validated else DIAGNOSTIC_ONLY

    @property
    def reason(self) -> str:
        return " ".join(self.reasons)


def _latest(days: list[date], day: date) -> date | None:
    i = bisect_right(days, day)
    return days[i - 1] if i else None


def _recorded_lists(db: Session, days: list[date]) -> tuple[dict[date, set[str]], set[str]]:
    """({day: its recorded stocks}, the ones that are active instruments now), in three queries. A run leaves
    inactive instruments out (`brain_universe`), so only an active one can be missing from it."""
    lists: dict[date, set[str]] = defaultdict(set)
    for day, symbol in db.execute(
        select(WatchlistSnapshot.snapshot_date, WatchlistSnapshot.symbol).where(
            WatchlistSnapshot.snapshot_date.in_(days)
        )
    ):
        lists[day].add(symbol.upper())
    for day, strategies in db.execute(
        select(StrategySymbolSnapshot.snapshot_date, StrategySymbolSnapshot.strategies).where(
            StrategySymbolSnapshot.snapshot_date.in_(days)
        )
    ):
        lists[day] |= {s.upper() for entry in strategies for s in entry["symbols"]}
    every = sorted({s for symbols in lists.values() for s in symbols})
    active = db.execute(
        select(Instrument.tradingsymbol).where(
            Instrument.is_active.is_(True), Instrument.tradingsymbol.in_(every)
        )
    ).scalars()
    return lists, set(active)


def _stock_reasons(recorded: set[str], active: set[str], looked_at: Iterable[str] | None) -> list[str]:
    if looked_at is None:
        return [UNKNOWN_STOCKS]
    seen = {s.upper() for s in looked_at}
    out = []
    if missing := (recorded & active) - seen:
        out.append(f"{len(missing)} stock(s) on that day's recorded list were not looked at.")
    if extra := seen - recorded:
        out.append(f"{len(extra)} stock(s) looked at were not on that day's recorded list.")
    return out or ([] if seen else ["No stock was looked at."])


def _stock_verdict(
    day: date, recorded: set[str], active: set[str], looked_at: Iterable[str] | None
) -> ResearchValidity:
    seen = None if looked_at is None else {s.upper() for s in looked_at}
    inactive = 0 if seen is None else len(recorded - active - seen)
    return ResearchValidity(day, tuple(_stock_reasons(recorded, active, seen)), inactive)


def validity_of(db: Session, days: Iterable[date], *, stocks: Stocks = None) -> dict[date, ResearchValidity]:
    """The verdict for each day, in a fixed number of queries however many days are asked: two, and three more
    when `stocks` gives the stocks of each day."""
    out = _record_validity(db, days)
    if stocks is None:
        return out
    if isinstance(stocks, str):
        return {day: ResearchValidity(day, (*v.reasons, stocks)) for day, v in out.items()}
    good = [day for day, v in out.items() if v.validated]
    if good:
        lists, active = _recorded_lists(db, good)
        for day in good:
            out[day] = _stock_verdict(day, lists[day], active, stocks.get(day))
    return out


def runs_validity(db: Session, runs: Mapping[str, date]) -> dict[str, ResearchValidity]:
    """The verdict for each stored replay, {run id: its day}: a day can have several, over different stocks. A run
    stores one idea for every stock it looked at."""
    out: dict[str, ResearchValidity] = {}
    by_day = _record_validity(db, runs.values())
    looked_at: dict[str, set[str]] = defaultdict(set)
    if runs:
        for run_id, symbol in db.execute(
            select(BrainDecision.run_id, BrainDecision.symbol).where(
                BrainDecision.run_id.in_(list(runs)), BrainDecision.kind == "idea"
            )
        ):
            looked_at[run_id].add(symbol)
    good = [day for day, v in by_day.items() if v.validated]
    lists, active = _recorded_lists(db, good) if good else ({}, set())
    for run_id, day in runs.items():
        out[run_id] = by_day[day]
        if by_day[day].validated:
            out[run_id] = _stock_verdict(day, lists[day], active, looked_at[run_id])
    return out


def _record_validity(db: Session, days: Iterable[date]) -> dict[date, ResearchValidity]:
    """Whether both records exist for each day, in two queries."""
    wanted = sorted(set(days))
    if not wanted:
        return {}
    watchlist = sorted(
        db.execute(
            select(WatchlistSnapshot.snapshot_date)
            .where(WatchlistSnapshot.snapshot_date <= wanted[-1])
            .distinct()
        ).scalars()
    )
    written = dict(
        db.execute(
            select(StrategySymbolSnapshot.snapshot_date, StrategySymbolSnapshot.recorded_at).where(
                StrategySymbolSnapshot.snapshot_date <= wanted[-1]
            )
        ).all()
    )
    records = sorted(written)
    out: dict[date, ResearchValidity] = {}
    for day in wanted:
        reasons: list[str] = []
        if not clock.is_trading_day(day):
            reasons.append("Not a trading session.")
        snap = _latest(watchlist, day)
        if snap is None:
            reasons.append("No watchlist was recorded on or before this day.")
        elif snap != day:
            reasons.append(
                f"No watchlist was recorded on this day; the one of {snap.isoformat()} was carried forward."
            )
        record = _latest(records, day)
        if record is None:
            reasons.append("The strategy record had not started by this day.")
        elif record != day:
            reasons.append(
                f"No strategy list was recorded on this day; the one of {record.isoformat()} was carried forward."
            )
        elif written[day].astimezone(clock.IST).date() != day:
            reasons.append("The strategy list for this day was written after the day itself.")
        out[day] = ResearchValidity(day, tuple(reasons))
    return out


def research_validity(db: Session, session_day: date, *, stocks: Stocks = None) -> ResearchValidity:
    return validity_of(db, [session_day], stocks=stocks)[session_day]


def sessions_between(first: date | str, last: date | str) -> list[date]:
    """The trading sessions in [first, last] (dates or ISO text): what a report over a whole window is asked."""
    lo, hi = date.fromisoformat(str(first)), date.fromisoformat(str(last))
    window = (lo + timedelta(days=n) for n in range((hi - lo).days + 1))
    return [d for d in window if clock.is_trading_day(d)]


def research_summary(db: Session, days: Iterable[date], *, stocks: Stocks = None) -> dict:
    """The JSON block a report carries. `status` is validated only when there is at least one day and every
    day passes: a result that cannot be split by day (an account run) is validated only as a whole."""
    verdicts = validity_of(db, days, stocks=stocks)
    good = [d.isoformat() for d, v in verdicts.items() if v.validated]
    bad = {d.isoformat(): v.reason for d, v in verdicts.items() if not v.validated}
    return {
        "status": VALIDATED if good and not bad else DIAGNOSTIC_ONLY,
        "rule": RULE,
        "stocks_checked": stocks is not None and not isinstance(stocks, str),
        "validated_days": good,
        "diagnostic_days": bad,
        "inactive_days": {d.isoformat(): v.inactive for d, v in verdicts.items() if v.inactive},
    }


def plain_lines(research: dict, *, whole: bool = False) -> list[str]:
    """The same block in plain English. `whole`: the numbers are not split by day, so say whether the whole
    result counts."""
    good, bad = research["validated_days"], research["diagnostic_days"]
    if whole and research["status"] != VALIDATED:
        head = "DIAGNOSTIC ONLY: this result is not validated research."
    elif whole:
        head = "Validated research."
    else:
        head = "Only validated sessions are counted in the research numbers."
    lines = [f"{head} {len(good)} validated session(s), {len(bad)} diagnostic only. {research['rule']}"]
    if whole and len(bad) > MAX_LISTED_DAYS:
        first, last = min(bad), max(bad)
        lines.append(f"- {len(bad)} day(s) from {first} to {last} are diagnostic only. {first}: {bad[first]}")
    else:
        lines += [f"- {day} diagnostic only: {why}" for day, why in bad.items()]
    lines += [
        f"- {day}: {n} recorded stock(s) are not active today, so they were not checked."
        for day, n in research.get("inactive_days", {}).items()  # absent in a report stored before V3-A-13
    ]
    return lines
