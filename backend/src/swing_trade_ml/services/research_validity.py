# ruff: noqa: E501 (plain-English text)
"""Which historical sessions may count as validated research (V2-M01-T07 decision D2, owner, 24 Dec 2026).

"Validated research means historical runs used for quantitative evaluation or presented as verified historical
evidence. Require same-session universe coverage. Missing or stale snapshots are diagnostic-only and must not
count as validated research. Do not change live scanning behaviour."

A session is validated only when BOTH parts of the universe were recorded for that exact day: the watchlist
snapshot and the dated strategy-symbol record (which must also have been written on that day). Anything older
(carried forward), missing or written later is diagnostic only. The strategy record has no backfill, so a day
before it started can never be validated.

Only for reports over historical runs. Live scans and live runs never ask. Only SELECTs run.
Limit: watchlist snapshots carry no write time, so a rewrite later on the same day cannot be seen.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core import market_session as clock
from swing_trade_ml.db.models.market import WatchlistSnapshot
from swing_trade_ml.db.models.strategy_symbols import StrategySymbolSnapshot

VALIDATED = "validated"
DIAGNOSTIC_ONLY = "diagnostic_only"
MAX_LISTED_DAYS = 10  # a whole-run label over a longer history names the range, not every day
RULE = (
    "Validated research needs the watchlist snapshot and the strategy list recorded on that same session. "
    "Days before the strategy record started can never be validated."
)


# D2 on screen (TM-046): the sentence every surface shows beside evidence from past runs that have no
# same-session record of the stock list (score_evidence_barrier.json, score_reliability.json). One wording,
# set here; screens print it as sent. It labels only: no number, word or decision reads it.
PAST_TEST_NOTE = (
    "Past test only. The stock list was not recorded on those days, so this is not proof of how the "
    "score performs."
)


def past_test_label() -> dict[str, str]:
    """The two display fields added beside past-test evidence."""
    return {"research_status": DIAGNOSTIC_ONLY, "research_note": PAST_TEST_NOTE}


@dataclass(frozen=True)
class ResearchValidity:
    day: date
    reasons: tuple[str, ...]  # empty when validated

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


def validity_of(db: Session, days: Iterable[date]) -> dict[date, ResearchValidity]:
    """The verdict for each day, in two queries however many days are asked."""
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


def research_validity(db: Session, session_day: date) -> ResearchValidity:
    return validity_of(db, [session_day])[session_day]


def sessions_between(first: date | str, last: date | str) -> list[date]:
    """The trading sessions in [first, last] (dates or ISO text): what a report over a whole window is asked."""
    lo, hi = date.fromisoformat(str(first)), date.fromisoformat(str(last))
    window = (lo + timedelta(days=n) for n in range((hi - lo).days + 1))
    return [d for d in window if clock.is_trading_day(d)]


def research_summary(db: Session, days: Iterable[date]) -> dict:
    """The JSON block a report carries. `status` is validated only when there is at least one day and every
    day passes: a result that cannot be split by day (an account run) is validated only as a whole."""
    verdicts = validity_of(db, days)
    good = [d.isoformat() for d, v in verdicts.items() if v.validated]
    bad = {d.isoformat(): v.reason for d, v in verdicts.items() if not v.validated}
    return {
        "status": VALIDATED if good and not bad else DIAGNOSTIC_ONLY,
        "rule": RULE,
        "validated_days": good,
        "diagnostic_days": bad,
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
    return lines
