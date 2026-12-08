"""Split- and bonus-adjusted daily candles, computed on read (#464 Part B helper, unwired).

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
end of the ``as_of`` day (India time) is used. Candle days are India days. It writes nothing, and
nothing in the scoring or trading path calls it: wiring it in needs the owner's freeze approval
(docs/design/464-part-b-adjusted-prices.md).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import UpcomingEvent
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services.split_adjustment import (
    UNADJUSTED,
    SplitRatio,
    StepFinding,
    assess_event,
    parse_event_ratio,
    ratio_from_action,
)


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


def _known_cutoff(as_of: date) -> datetime:
    """Rows stored after the end of the as_of day (India time) were not known on that day."""
    return datetime.combine(as_of + timedelta(days=1), time(0, 0), tzinfo=IST)


def _events(db: Session, symbol: str, as_of: date) -> list[tuple[date, SplitRatio]]:
    """One split/bonus per ex-date for this stock, as known by as_of. A recorded ratio beats event text."""
    cutoff = _known_cutoff(as_of)
    out: dict[date, SplitRatio] = {}
    for day, detail in db.execute(
        select(UpcomingEvent.event_date, UpcomingEvent.detail).where(
            UpcomingEvent.symbol == symbol,
            UpcomingEvent.kind == "corporate_action",
            UpcomingEvent.event_date <= as_of,
            UpcomingEvent.created_at < cutoff,
        )
    ).all():
        ratio = parse_event_ratio(detail or "")
        if ratio is not None:
            out[day] = ratio
    for action in db.execute(
        select(CorporateAction).where(
            CorporateAction.symbol == symbol,
            CorporateAction.kind.in_(("split", "bonus")),
            CorporateAction.ex_date <= as_of,
            CorporateAction.created_at < cutoff,
        )
    ).scalars():
        ratio = ratio_from_action(action.kind, action.ratio_numerator, action.ratio_denominator)
        existing = out.get(action.ex_date)
        if ratio is not None and (ratio.factor is not None or existing is None or existing.factor is None):
            out[action.ex_date] = ratio
    return sorted(out.items())


def load_adjusted_bars(db: Session, symbol: str, as_of: date) -> AdjustedHistory:
    """The stock's stored daily candles up to as_of, adjusted for the splits and bonuses known by then."""
    instrument_id = db.execute(
        select(Instrument.id).where(Instrument.tradingsymbol == symbol).order_by(Instrument.id).limit(1)
    ).scalar_one_or_none()
    if instrument_id is None:
        return AdjustedHistory((), (), ())
    end = datetime.combine(as_of + timedelta(days=1), time(0, 0), tzinfo=IST)
    rows = db.execute(
        select(Candle.ts, Candle.open, Candle.high, Candle.low, Candle.close, Candle.volume)
        .where(Candle.instrument_id == instrument_id, Candle.interval == "day", Candle.ts < end)
        .order_by(Candle.ts)
    ).all()
    bars = [
        Bar(ts.astimezone(IST).date(), float(o), float(h), float(lo), float(c), float(v or 0))
        for ts, o, h, lo, c, v in rows
        if c is not None
    ]
    return adjust_bars(bars, _events(db, symbol, as_of), as_of, symbol)
