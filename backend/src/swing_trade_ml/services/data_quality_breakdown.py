"""Why is a stock's data quality what it is? The single M01 score, split into named components (#771).

M01 (`brain/modules/m01_quality`, trial-frozen) turns every problem into a fixed penalty off 1.0 and gives one
number. This module sits BESIDE it and never changes it: the M01 score and `fresh` flag come straight from
`assess_bars`, and the same penalties are shown under five names, each with a plain-English reason:

    freshness                   is the newest price the one expected today?
    completeness                enough history, and no holes in the recent days?
    plausibility                real volume, and a usable latest close?
    consistency                 do each bar's high, low and close fit together?
    corporate_action_integrity  is every big one-day jump explained by a split or bonus on record?

The component penalties add up to exactly M01's penalty, so `1 - sum(penalties)` is M01's score (a test checks
this on many fictional stocks, so the two cannot drift apart). The thresholds and penalty sizes are imported
from M01, not copied. The rules themselves are re-expressed here because M01 has no per-rule helpers and
cannot be edited.

Not measured, on purpose: source confidence and cross-source agreement. There is one price source (Kite), so
any such number would be invented. They are listed in `not_measured` with that reason.

Read-only and point in time: `breakdown_at` reads bars only through `DatedReader` (bounded by `as_of`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from itertools import pairwise
from typing import Any

import pandas as pd

from swing_trade_ml.brain.modules.m01_quality.quality import (
    MAX_GAP_TRADING_DAYS,
    MIN_BARS,
    PENALTY,
    SPIKE_MOVE,
    assess_bars,
    expected_bar_day,
    trading_days_between,
)
from swing_trade_ml.core.bar_freshness import due_session

FRESHNESS = "freshness"
COMPLETENESS = "completeness"
PLAUSIBILITY = "plausibility"
CONSISTENCY = "consistency"
CA_INTEGRITY = "corporate_action_integrity"
COMPONENT_NAMES = (FRESHNESS, COMPLETENESS, PLAUSIBILITY, CONSISTENCY, CA_INTEGRITY)

NOT_MEASURED = (
    {
        "name": "source_confidence",
        "reason": "Not measured: there is one price source (Kite), so a confidence score would be invented.",
    },
    {
        "name": "cross_source_agreement",
        "reason": "Not measured: there is only one price source, so there is nothing to compare it with.",
    },
)

_OK_REASON = {
    FRESHNESS: "The newest price is the one expected today.",
    COMPLETENESS: "There is enough price history and no recent gaps.",
    PLAUSIBILITY: "Trading volume and the latest close look normal.",
    CONSISTENCY: "Every recent bar's high, low and close fit together.",
    CA_INTEGRITY: "No unexplained big jumps; any split or bonus is on record.",
}


@dataclass(frozen=True)
class Component:
    name: str
    score: float  # 1.0 = no problem; each problem takes M01's own penalty off
    penalty: float
    ok: bool
    reason: str  # plain English; the problems found, or why it is fine
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class QualityBreakdown:
    symbol: str
    as_of: str | None
    score: float  # M01's single score, unchanged
    fresh: bool  # M01's fresh flag, unchanged
    last_bar_date: str | None
    components: tuple[Component, ...]
    not_measured: tuple[dict, ...] = NOT_MEASURED

    @property
    def no_bars(self) -> bool:
        """The one definition of "this stock has no price bars at all": a missing read, never a score of 0.
        (A stale stock still has bars, so it keeps its real score.)"""
        return self.last_bar_date is None

    @property
    def total_penalty(self) -> float:
        return round(sum(c.penalty for c in self.components), 4)

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["components"] = [asdict(c) for c in self.components]
        out["not_measured"] = list(self.not_measured)
        return out


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _component(name: str, penalty: float, details: list[str]) -> Component:
    penalty = round(penalty, 4)
    return Component(
        name=name,
        score=round(max(0.0, 1.0 - penalty), 4),
        penalty=penalty,
        ok=penalty == 0.0,
        reason=" ".join(details) if details else _OK_REASON[name],
        details=tuple(details),
    )


def breakdown_for_bars(
    symbol: str,
    bars: pd.DataFrame,
    expected_day: date,
    action_days: set[date],
    min_bars: int = MIN_BARS,
    as_of: datetime | None = None,
) -> QualityBreakdown:
    """Same inputs as M01's `assess_bars`; returns M01's score plus the named components."""
    m01 = assess_bars(symbol, bars, expected_day, action_days, min_bars=min_bars, as_of=as_of)
    stamp = as_of.isoformat() if as_of is not None else None
    if bars.empty:
        gone = "No price data for this stock."
        parts = tuple(
            Component(n, 0.0, 1.0 if n == FRESHNESS else 0.0, False, gone, (gone,)) for n in COMPONENT_NAMES
        )
        return QualityBreakdown(symbol, stamp, m01.score, m01.fresh, None, parts)

    days = list(bars["day"])
    last_day = days[-1]
    pen = dict.fromkeys(COMPONENT_NAMES, 0.0)
    why: dict[str, list[str]] = {n: [] for n in COMPONENT_NAMES}

    behind = trading_days_between(last_day, expected_day)
    if behind:
        pen[FRESHNESS] += PENALTY["behind_1"] if behind == 1 else PENALTY["behind_2plus"]
        if as_of is not None and last_day >= due_session(as_of):
            why[FRESHNESS].append(f"Waiting for today's price; the last one is from {last_day:%d %b %Y}.")
        else:
            why[FRESHNESS].append(
                f"Last price is from {last_day:%d %b %Y}, {_plural(behind, 'trading day')} old."
            )

    if len(bars) < min_bars:
        pen[COMPLETENESS] += PENALTY["short_history"]
        why[COMPLETENESS].append(f"Only {len(bars)} days of history (the model needs {min_bars}).")
    widest = max((trading_days_between(a, b) for a, b in pairwise(days[-60:])), default=0)
    if widest > MAX_GAP_TRADING_DAYS:
        pen[COMPLETENESS] += PENALTY["gap"]
        why[COMPLETENESS].append(f"Recent prices have a gap of {widest} trading days.")

    if (bars.tail(5)["volume"] <= 0).any():
        pen[PLAUSIBILITY] += PENALTY["zero_volume"]
        why[PLAUSIBILITY].append("Zero trading volume in the last 5 days.")

    tail = bars.tail(20)
    impossible = (tail["high"] < tail["low"]) | (tail["close"] > tail["high"]) | (tail["close"] < tail["low"])
    if impossible.any():
        pen[CONSISTENCY] += PENALTY["impossible"]
        bad_day = tail.loc[impossible, "day"].iloc[-1]
        why[CONSISTENCY].append(
            f"An impossible price bar on {bad_day:%d %b} (high, low and close do not fit)."
        )

    last20 = bars.tail(21).reset_index(drop=True)
    moves = last20["close"].pct_change()
    spikes = [
        (last20.loc[i, "day"], moves[i])
        for i in range(1, len(last20))
        if abs(moves[i]) > SPIKE_MOVE and last20.loc[i, "day"] not in action_days
    ]
    if spikes:
        pen[CA_INTEGRITY] += PENALTY["spike"]
        for day, move in spikes[:3]:
            why[CA_INTEGRITY].append(
                f"Price moved {abs(move):.0%} on {day:%d %b} with no split or bonus on record."
            )

    last_close = bars["close"].iloc[-1]
    if bool(pd.isna(last_close) or last_close <= 0):
        # M01 caps this at a total penalty of 1.0 (never usable): the extra goes to plausibility.
        pen[PLAUSIBILITY] += max(0.0, 1.0 - sum(pen.values()))
        why[PLAUSIBILITY].append(f"The latest close ({last_day:%d %b %Y}) is missing or not a valid price.")

    parts = tuple(_component(n, pen[n], why[n]) for n in COMPONENT_NAMES)
    return QualityBreakdown(symbol, stamp, m01.score, m01.fresh, m01.last_bar_date, parts)


def breakdown_at(reader, symbol: str, as_of: datetime) -> QualityBreakdown:
    """The breakdown for one stock as it looked at `as_of`. Bars come only through the `DatedReader`."""
    return breakdown_for_bars(
        symbol,
        reader.recent_bars(symbol),
        expected_bar_day(as_of),
        reader.action_days().get(symbol, set()),
        as_of=as_of,
    )
