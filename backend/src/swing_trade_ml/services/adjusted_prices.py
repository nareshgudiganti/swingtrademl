"""Split- and bonus-adjusted daily candles, computed on read (#464 Part B helper; no score uses it).

Stored candles are raw prices. On a split or bonus ex-date the price falls by the action's ratio
although nothing happened to the company. This helper returns the history as if the action had
always been in place: every bar before the ex-date has its prices divided by the factor and its
volume multiplied by it.

It adjusts only what the Part A detector (``services/split_adjustment.py``) confirms: the stored
step on the ex-date must match the recorded ratio ("unadjusted"). History that already looks
adjusted, a step that does not match the ratio, or a ratio that was never recorded are all left
as stored, so a wrong ratio can never rescale good prices. Splits and bonuses only; dividends and
other kinds never change prices.

Point-in-time: no candle after ``as_of``, no ex-date after it, and no event row stored after the
run instant ``known_at`` (for date-only callers: after the end of the ``as_of`` day, India time).
Candle days are India days. It writes nothing, and nothing in the scoring or trading path calls it:
wiring it in needs the owner's freeze approval (docs/design/464-part-b-adjusted-prices.md).
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services import split_adjustment
from swing_trade_ml.services.split_adjustment import UNADJUSTED, SplitRatio, StepFinding, assess_event


@dataclass(frozen=True, slots=True)
class Bar:
    day: date  # India trading day
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True, slots=True)
class AdjustedHistory:
    bars: tuple[Bar, ...]  # up to as_of, oldest first
    applied: tuple[StepFinding, ...]  # actions the history was adjusted for
    skipped: tuple[StepFinding, ...]  # known actions left as stored, with the detector's reason


def adjust_bars(
    bars: Sequence[Bar], events: Iterable[tuple[date, SplitRatio]], as_of: date, symbol: str = ""
) -> AdjustedHistory:
    """Adjust raw bars for the split/bonus steps the stored prices still carry. Pure: inputs unchanged."""
    known = sorted((b for b in bars if b.day <= as_of), key=lambda b: b.day)
    closes = [(b.day, b.close) for b in known]
    applied: list[StepFinding] = []
    skipped: list[StepFinding] = []
    for ex_date, ratio in sorted(events, key=lambda e: e[0]):
        finding = assess_event(symbol, ex_date, ratio, closes, as_of)
        if finding is None:  # ex-date after as_of: not known yet
            continue
        if finding.status == UNADJUSTED and ratio.factor is not None:
            applied.append(finding)
        else:
            skipped.append(finding)
    out = []
    for bar in known:
        k = 1.0
        for finding in applied:
            if bar.day < finding.ex_date:
                k *= float(finding.ratio.factor)
        if k == 1.0:
            out.append(bar)
        else:
            out.append(
                replace(
                    bar,
                    open=bar.open / k,
                    high=bar.high / k,
                    low=bar.low / k,
                    close=bar.close / k,
                    volume=bar.volume * k,
                )
            )
    return AdjustedHistory(tuple(out), tuple(applied), tuple(skipped))


# --------------------------------------------------------------------------- database read (no writes)


def _events_by_day(
    db: Session, symbol: str, as_of: date, known_at: datetime | None
) -> list[tuple[date, SplitRatio]]:
    """This stock's split/bonus events known by then (Part A's reader, whole history), one per ex-date.

    A split and a bonus on the same day leave one stored step, their product: they are combined, and when
    either ratio is not recorded the combined factor is unknown, so the day is never adjusted."""
    by_day: dict[date, list[SplitRatio]] = defaultdict(list)
    for _, _, ex_date, ratio, _ in split_adjustment._events(
        db, as_of, symbol=symbol, since=date.min, known_at=known_at
    ):
        by_day[ex_date].append(ratio)
    out = []
    for day, ratios in sorted(by_day.items()):
        if len(ratios) == 1:
            out.append((day, ratios[0]))
            continue
        factors = [r.factor for r in ratios]
        factor = None if any(f is None for f in factors) else math.prod(factors, start=Fraction(1))
        out.append(
            (day, SplitRatio("+".join(r.kind for r in ratios), factor, " and ".join(r.label for r in ratios)))
        )
    return out


def load_adjusted_bars(
    db: Session, symbol: str, as_of: date, known_at: datetime | None = None
) -> AdjustedHistory:
    """The stock's stored daily candles up to as_of, adjusted for the splits and bonuses known by then.

    ``known_at`` is the run instant (the Brain reader's ``as_of``): only records entered at or before
    it count, as in ``DatedReader.event_rows``. Without it (date-only callers) the whole as_of day
    counts, India time."""
    instrument_id = db.execute(
        select(Instrument.id).where(
            Instrument.tradingsymbol == symbol,
            Instrument.exchange == "NSE",
            Instrument.is_active.is_(True),
        )
    ).scalar_one_or_none()
    if instrument_id is None:
        return AdjustedHistory((), (), ())
    rows = db.execute(
        select(Candle.ts, Candle.open, Candle.high, Candle.low, Candle.close, Candle.volume)
        .where(
            Candle.instrument_id == instrument_id,
            Candle.interval == "day",
            Candle.ts < split_adjustment._known_cutoff(as_of),
        )
        .order_by(Candle.ts)
    ).all()
    bars = [
        Bar(ts.astimezone(IST).date(), float(o), float(h), float(lo), float(c), float(v or 0))
        for ts, o, h, lo, c, v in rows
        if c is not None
    ]
    return adjust_bars(bars, _events_by_day(db, symbol, as_of, known_at), as_of, symbol)
