"""Find split and bonus price steps that the stored daily candles were never adjusted for (#464, read-only).

Stored candles are raw prices. On a split or bonus ex-date the price falls by the action's ratio although
nothing happened to the company. If the stored step matches the recorded ratio, the history is NOT adjusted,
and every model input whose look-back window still holds that step (up to 252 sessions for the 52-week
inputs) is distorted.

This module only finds and reports that. It changes no candle, feature, score or decision, and nothing in
the scoring or trading path reads it. Everything is bounded by ``as_of``: events stored after that day,
ex-dates after it and candles after it are never used.

Factor convention, as in ``services/corporate_action_accounting.py``: shares are multiplied by the factor
and every price is divided by it (split 10 -> 2 is 5, bonus 1:2 is 3/2). An unadjusted step therefore has
previous close / ex-date close ~= factor.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import UpcomingEvent
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.services.corporate_action_accounting import factor as accounting_factor
from swing_trade_ml.services.split_check import _is_split_or_bonus

UNADJUSTED = "unadjusted"  # the stored step matches the ratio: history is raw
ADJUSTED = "adjusted"  # no step on the ex-date: history was restated
UNCLEAR = "unclear"  # neither, or a ratio too small to tell apart from an ordinary day
NO_PRICES = "no_prices"  # no stored bar on both sides of the ex-date

LOOKBACK_SESSIONS = 252  # the longest model input window (52-week high/low)
MATCH_TOLERANCE = math.log(1.15)  # an ordinary day's move on top of the step
MIN_TELLABLE = math.log(1.25)  # smaller ratios look like a normal day (a 1:10 bonus is a 9% step)
UNKNOWN_RATIO_STEP = math.log(1.30)  # ratio not recorded: a 30%+ step is treated as raw, as split_check does
MAX_EX_GAP_DAYS = 7  # how far past the ex-date the first stored bar may be
EVENT_LOOKBACK_DAYS = 400  # calendar days that safely cover 252 sessions

RULE = (
    "A split or bonus is 'not adjusted' when the stored price on its ex-date drops by the action's own ratio "
    "(within 15%). Inputs that look back up to 252 sessions still hold that drop until it leaves the window."
)
NOTE = (
    "Read-only. No scores, trades or prices are changed. Fixing this needs the owner's trial-change approval "
    "(docs/architecture/464-split-adjustment.md)."
)

_FACE_VALUE = re.compile(r"from\s*rs\.?\s*([\d.]+).*?to\s*rs\.?\s*([\d.]+)", re.I | re.S)
_BONUS = re.compile(r"(\d+)\s*:\s*(\d+)")


@dataclass(frozen=True, slots=True)
class SplitRatio:
    kind: str  # split | bonus
    factor: Fraction | None  # None when the ratio is not recorded
    label: str


@dataclass(frozen=True, slots=True)
class StepFinding:
    symbol: str
    ex_date: date
    ratio: SplitRatio
    status: str
    prev_close: float | None
    ex_close: float | None
    sessions_since: int  # stored sessions from the ex-date bar to as_of, counting both
    lookback: int
    source: str = "upcoming_events"  # or corporate_actions

    @property
    def sessions_left(self) -> int:
        return max(0, self.lookback - self.sessions_since) if self.status != NO_PRICES else 0

    @property
    def in_window(self) -> bool:
        return self.sessions_left > 0

    @property
    def message(self) -> str:
        when = f"{self.ex_date.day} {self.ex_date.strftime('%b %Y')}"
        head = f"{self.symbol}: {self.ratio.label} on {when}"
        if self.status == UNADJUSTED:
            if not self.in_window:
                return (
                    f"{head}; stored prices are not adjusted, but the step is older than every input window."
                )
            return (
                f"{head}; stored prices are not adjusted, so its scores may be distorted for about "
                f"{self.sessions_left} more sessions."
            )
        if self.status == ADJUSTED:
            return f"{head}; stored prices look adjusted (no step on the ex-date)."
        if self.status == NO_PRICES:
            return f"{head}; no stored prices on both sides of the ex-date, so it cannot be checked."
        return f"{head}; the price move on the ex-date does not match the ratio, so it cannot be told."


def _number(text: str) -> Fraction | None:
    try:
        value = Fraction(Decimal(text.strip(".")))
    except (InvalidOperation, ValueError):
        return None
    return value if value > 0 else None


def _fmt(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else f"{float(value):g}"


def _split_label(k: Fraction) -> str:
    return f"{k.numerator}-for-{k.denominator} split"


def parse_event_ratio(detail: str) -> SplitRatio | None:
    """The ratio in an ``upcoming_events`` text. None unless it is a split or bonus (dividends too)."""
    if not detail or not _is_split_or_bonus(detail):
        return None
    if "split" in detail.lower():
        m = _FACE_VALUE.search(detail)
        old, new = (_number(m.group(1)), _number(m.group(2))) if m else (None, None)
        if old and new:
            return SplitRatio("split", old / new, _split_label(old / new))
        return SplitRatio("split", None, "split (ratio not recorded)")
    m = _BONUS.search(detail)
    if m and int(m.group(1)) > 0 and int(m.group(2)) > 0:
        n, d = int(m.group(1)), int(m.group(2))
        return SplitRatio("bonus", 1 + Fraction(n, d), f"{n}:{d} bonus")
    return SplitRatio("bonus", None, "bonus (ratio not recorded)")


def ratio_from_action(kind: str, numerator: int | None, denominator: int | None) -> SplitRatio | None:
    """The ratio of a ``corporate_actions`` row, by the accounting rules. None unless split/bonus."""
    if kind not in ("split", "bonus"):
        return None
    k = accounting_factor(kind, numerator, denominator)
    if k is None:
        return SplitRatio(kind, None, f"{kind} (ratio not recorded)")
    label = _split_label(k) if kind == "split" else f"{numerator}:{denominator} bonus"
    return SplitRatio(kind, k, label)


def classify_step(prev_close: float, close: float, factor: Fraction | None) -> str:
    """Compare the stored ex-date step (previous close / ex-date close) with the action's factor."""
    if prev_close <= 0 or close <= 0:
        return UNCLEAR
    observed = math.log(prev_close / close)
    if factor is None:
        if abs(observed) >= UNKNOWN_RATIO_STEP:
            return UNADJUSTED
        return ADJUSTED if abs(observed) <= MATCH_TOLERANCE else UNCLEAR
    expected = math.log(factor)
    if abs(expected) < MIN_TELLABLE:
        return UNCLEAR
    if abs(observed - expected) <= MATCH_TOLERANCE:
        return UNADJUSTED
    return ADJUSTED if abs(observed) <= MATCH_TOLERANCE else UNCLEAR


def assess_event(
    symbol: str,
    ex_date: date,
    ratio: SplitRatio,
    bars: list[tuple[date, float]],
    as_of: date,
    lookback: int = LOOKBACK_SESSIONS,
) -> StepFinding | None:
    """One event against the stock's stored (IST day, close) bars. None when the ex-date is after as_of."""
    if ex_date > as_of:
        return None
    known = sorted(b for b in bars if b[0] <= as_of)
    before = [b for b in known if b[0] < ex_date]
    after = [b for b in known if ex_date <= b[0] <= ex_date + timedelta(days=MAX_EX_GAP_DAYS)]
    if not before or not after:
        return StepFinding(symbol, ex_date, ratio, NO_PRICES, None, None, 0, lookback)
    prev_close, (ex_bar_day, ex_close) = before[-1][1], after[0]
    sessions_since = sum(1 for day, _ in known if day >= ex_bar_day)
    status = classify_step(prev_close, ex_close, ratio.factor)
    return StepFinding(symbol, ex_date, ratio, status, prev_close, ex_close, sessions_since, lookback)


# --------------------------------------------------------------------------- database wrapper (reads only)


def _bar_ts(day: date) -> datetime:
    """Daily candle timestamp: IST midnight of the trading day."""
    return datetime.combine(day, time(0, 0), tzinfo=IST)


def _known_cutoff(as_of: date) -> datetime:
    """Rows stored after the end of the as_of day (IST) were not known on that day."""
    return datetime.combine(as_of + timedelta(days=1), time(0, 0), tzinfo=IST)


def _events(
    db: Session,
    as_of: date,
    *,
    symbol: str | None = None,
    since: date | None = None,
    known_at: datetime | None = None,
) -> list[tuple[str, int | None, date, SplitRatio, str]]:
    """(symbol, instrument_id, ex_date, ratio, source), one per stock, ex-date and kind (split / bonus).

    A recorded corporate action with a known ratio wins over the event text of the same kind. A split
    and a bonus on the same day are two entries. Known by: ``created_at <= known_at`` when a run instant
    is given (the Brain reader's rule), else anything stored before the end of the as_of day (India
    time). Defaults: every stock, ex-dates in the last ~400 days."""
    since = since if since is not None else as_of - timedelta(days=EVENT_LOOKBACK_DAYS)
    ev_known = (
        UpcomingEvent.created_at <= known_at if known_at else UpcomingEvent.created_at < _known_cutoff(as_of)
    )
    ca_known = (
        CorporateAction.created_at <= known_at
        if known_at
        else CorporateAction.created_at < _known_cutoff(as_of)
    )
    ev_where = [UpcomingEvent.kind == "corporate_action", UpcomingEvent.event_date >= since]
    ca_where = [CorporateAction.kind.in_(("split", "bonus")), CorporateAction.ex_date >= since]
    if symbol is not None:
        ev_where.append(UpcomingEvent.symbol == symbol)
        ca_where.append(CorporateAction.symbol == symbol)
    out: dict[tuple[str, date, str], tuple[str, int | None, date, SplitRatio, str]] = {}
    for sym, day, detail in db.execute(
        select(UpcomingEvent.symbol, UpcomingEvent.event_date, UpcomingEvent.detail).where(
            *ev_where, UpcomingEvent.event_date <= as_of, ev_known
        )
    ).all():
        ratio = parse_event_ratio(detail or "")
        if ratio is not None:
            out[(sym, day, ratio.kind)] = (sym, None, day, ratio, "upcoming_events")
    for action in db.execute(
        select(CorporateAction).where(*ca_where, CorporateAction.ex_date <= as_of, ca_known)
    ).scalars():
        ratio = ratio_from_action(action.kind, action.ratio_numerator, action.ratio_denominator)
        key = (action.symbol, action.ex_date, action.kind)
        existing = out.get(key)
        if ratio is not None and (ratio.factor is not None or existing is None or existing[3].factor is None):
            out[key] = (
                action.symbol,
                action.instrument_id,
                action.ex_date,
                ratio,
                "corporate_actions",
            )
    return sorted(out.values(), key=lambda e: (e[0], e[2]))


def _closes(db: Session, instrument_id: int, since: date, as_of: date) -> list[tuple[date, float]]:
    rows = db.execute(
        select(Candle.ts, Candle.close).where(
            Candle.instrument_id == instrument_id,
            Candle.interval == "day",
            Candle.ts >= _bar_ts(since),
            Candle.ts < _bar_ts(as_of + timedelta(days=1)),
        )
    ).all()
    return [(ts.astimezone(IST).date(), float(close)) for ts, close in rows if close is not None]


def find_split_steps(
    db: Session, as_of: date, lookback: int = LOOKBACK_SESSIONS, *, symbol_only: str | None = None
) -> list[StepFinding]:
    """Every recorded split/bonus with an ex-date in the last ~400 days, checked against stored candles.
    `symbol_only` narrows it to one stock (the stock page's note); that stock's answer is the same."""
    findings: list[StepFinding] = []
    for symbol, instrument_id, ex_date, ratio, source in _events(db, as_of, symbol=symbol_only):
        if instrument_id is None:
            instrument_id = db.execute(
                select(Instrument.id).where(
                    Instrument.tradingsymbol == symbol,
                    Instrument.exchange == "NSE",
                    Instrument.is_active.is_(True),
                )
            ).scalar_one_or_none()
        bars = (
            _closes(db, instrument_id, ex_date - timedelta(days=MAX_EX_GAP_DAYS + 7), as_of)
            if instrument_id
            else []
        )
        finding = assess_event(symbol, ex_date, ratio, bars, as_of, lookback)
        if finding is not None:
            findings.append(replace(finding, source=source))
    return findings


def build_split_report(
    db: Session, as_of: date | None = None, lookback: int = LOOKBACK_SESSIONS
) -> dict[str, Any]:
    """Admin screen: stocks whose last `lookback` sessions hold a split/bonus step never adjusted for."""
    as_of = as_of or datetime.now(UTC).astimezone(IST).date()
    findings = find_split_steps(db, as_of, lookback)
    listed = [f for f in findings if f.status == UNADJUSTED and f.in_window]
    return {
        "as_of": as_of.isoformat(),
        "lookback_sessions": lookback,
        "rule": RULE,
        "note": NOTE,
        "checked": len(findings),
        "adjusted": sum(f.status == ADJUSTED for f in findings),
        "unclear": sum(f.status == UNCLEAR for f in findings),
        "no_prices": sum(f.status == NO_PRICES for f in findings),
        "stocks": [
            {
                "symbol": f.symbol,
                "ex_date": f.ex_date.isoformat(),
                "action": f.ratio.label,
                "source": f.source,
                "status": f.status,
                "prev_close": f.prev_close,
                "ex_close": f.ex_close,
                "sessions_since": f.sessions_since,
                "sessions_left": f.sessions_left,
                "message": f.message,
            }
            for f in listed
        ],
    }
