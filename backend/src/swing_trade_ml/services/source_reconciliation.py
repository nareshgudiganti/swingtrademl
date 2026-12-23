# ruff: noqa: E501 (long plain-English text)
"""Kite close against NSE bhavcopy close: agree, disagree or unknown (V2-M01-T09 S1). Display only, read only.

The one place two sources describe the same fact without any new provider: the NSE daily file the app already stores for
delivery percentages (`daily_delivery.close_price`) and the broker's daily bar (`candles.close`).

Contract (V2-M01-T09 audit, section 5): UNKNOWN is the default. `agree` and `disagree` are said only when both sides exist,
are usable, are provably the same stock and series, and nothing known could put them on different price bases:
- a split or bonus recorded with an ex-date after the day (stored Kite history can be split-adjusted while the NSE file is as
  traded) turns a disagreement into `unknown` (equal values are still `agree`);
- a Kite bar corrected after the NSE row was stored turns a disagreement into `unknown`;
- only series EQ is compared.
Kite stays the price reference for every decision; the NSE value is a cross-check only. Nothing here is stored, scored or
read by the Brain, a threshold or the entry filter. Owner-only route: `GET /ops/source-reconciliation`.
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.corporate_actions import CorporateAction
from swing_trade_ml.db.models.feeds import DailyDelivery, UpcomingEvent
from swing_trade_ml.db.models.market import Candle, CandleCorrection, Instrument
from swing_trade_ml.services.split_adjustment import parse_event_ratio

IST = ZoneInfo("Asia/Kolkata")
#: Relative gap inside which the two closes "agree" (0.1%). An owner decision (audit D1); the local data is 96% exactly equal.
DEFAULT_TOLERANCE = 0.001
MAX_ROWS = 500
SERIES = "EQ"

NOT_MEASURED = [
    "Volume: Kite candle volume against the NSE traded quantity (not compared here)",
    "Institutional flows and surveillance lists: one source each, so agreement cannot be measured",
    "Filings, mutual fund NAVs and the holiday list: one source each",
]
MESSAGE_EMPTY = "Not measured: no followed stock has both a stored Kite bar and an NSE file row for this day."


def compare_close(
    kite_close: float | None,
    nse_close: float | None,
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    split_after_day: bool = False,
    kite_changed_after_nse: bool = False,
    other_series_only: bool = False,
) -> tuple[str, str, str, float | None]:
    """(state, code, plain reason, diff in percent). `unknown` unless both sides are usable and provably comparable."""

    def usable(v: float | None) -> bool:
        return v is not None and not (isinstance(v, float) and math.isnan(v)) and v > 0

    if not usable(nse_close):
        if other_series_only:
            return (
                "unknown",
                "other_series_only",
                f"The NSE file has this stock only in a series other than {SERIES}.",
                None,
            )
        if nse_close is None:
            return "unknown", "no_nse_row", "No NSE file row is stored for this stock and day.", None
        return "unknown", "bad_nse_value", "The stored NSE close is not a usable price.", None
    if kite_close is None:
        return "unknown", "no_kite_bar", "No Kite bar is stored for this stock and day.", None
    if not usable(kite_close):
        return "unknown", "bad_kite_value", "The stored Kite close is not a usable price.", None
    diff = abs(kite_close / nse_close - 1.0)
    pct = round(diff * 100, 4)
    if diff <= tolerance:
        return (
            "agree",
            "within_tolerance",
            f"The two closes are within {tolerance * 100:g}% of each other.",
            pct,
        )
    if split_after_day:
        return (
            "unknown",
            "basis_may_differ",
            "A split or bonus is recorded after this day, so stored Kite history may be on a different price basis than the NSE file.",
            pct,
        )
    if kite_changed_after_nse:
        return (
            "unknown",
            "kite_changed_after_nse",
            "The Kite bar was changed after the NSE row was stored, so the two may not describe the same moment.",
            pct,
        )
    return (
        "disagree",
        "outside_tolerance",
        f"The two closes differ by {pct:g}%, more than {tolerance * 100:g}%.",
        pct,
    )


def _bar_ts(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=IST).astimezone(UTC)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(IST).isoformat() if dt is not None else None


def _split_symbols(db: Session, symbols: list[str], day: date, today: date) -> set[str]:
    """Symbols with a split or bonus whose ex-date is after `day` (and not in the future): their stored history may be adjusted."""
    out: set[str] = set()
    for sym, detail in db.execute(
        select(UpcomingEvent.symbol, UpcomingEvent.detail).where(
            UpcomingEvent.kind == "corporate_action",
            UpcomingEvent.symbol.in_(symbols),
            UpcomingEvent.event_date > day,
            UpcomingEvent.event_date <= today,
        )
    ):
        ratio = parse_event_ratio(detail or "")
        if ratio is not None:
            out.add(sym)
    out |= {
        sym
        for (sym,) in db.execute(
            select(CorporateAction.symbol).where(
                CorporateAction.symbol.in_(symbols),
                CorporateAction.kind.in_(("split", "bonus")),
                CorporateAction.ex_date > day,
                CorporateAction.ex_date <= today,
            )
        )
    }
    return out


def build(db: Session, day: date, now: datetime, *, tolerance: float = DEFAULT_TOLERANCE) -> dict[str, Any]:
    """The per-stock result for the followed stocks on `day`, as stored at `now`. Selects only."""
    instruments = list(
        db.scalars(
            select(Instrument)
            .where(
                Instrument.is_active.is_(True),
                Instrument.is_watchlisted.is_(True),
                Instrument.exchange == "NSE",
                Instrument.instrument_type == "EQ",
            )
            .order_by(Instrument.tradingsymbol)
        )
    )
    ids = [i.id for i in instruments]
    symbols = [i.tradingsymbol for i in instruments]
    ts = _bar_ts(day)
    kite = dict(
        db.execute(
            select(Candle.instrument_id, Candle.close).where(
                Candle.interval == "day", Candle.ts == ts, Candle.instrument_id.in_(ids)
            )
        ).all()
    )
    nse_eq: dict[str, tuple[float | None, datetime]] = {}
    other_series: set[str] = set()
    for sym, series, close, stored in db.execute(
        select(
            DailyDelivery.symbol, DailyDelivery.series, DailyDelivery.close_price, DailyDelivery.created_at
        ).where(DailyDelivery.trade_date == day, DailyDelivery.symbol.in_(symbols))
    ):
        if series == SERIES:
            nse_eq[sym] = (close, stored)
        else:
            other_series.add(sym)
    corrected = dict(
        db.execute(
            select(CandleCorrection.instrument_id, func.max(CandleCorrection.corrected_at))
            .where(
                CandleCorrection.interval == "day",
                CandleCorrection.ts == ts,
                CandleCorrection.instrument_id.in_(ids),
            )
            .group_by(CandleCorrection.instrument_id)
        ).all()
    )
    split_syms = _split_symbols(db, symbols, day, now.astimezone(IST).date())

    rows: list[dict[str, Any]] = []
    for inst in instruments:
        sym = inst.tradingsymbol
        close_kite = kite.get(inst.id)
        nse = nse_eq.get(sym)
        if close_kite is None and nse is None and sym not in other_series:
            continue  # nothing on either side for this stock and day: not a result
        changed = bool(nse and corrected.get(inst.id) and corrected[inst.id] > nse[1])
        state, code, reason, pct = compare_close(
            close_kite,
            nse[0] if nse else None,
            tolerance=tolerance,
            split_after_day=sym in split_syms,
            kite_changed_after_nse=changed,
            other_series_only=nse is None and sym in other_series,
        )
        rows.append(
            {
                "symbol": sym,
                "state": state,
                "code": code,
                "reason": reason,
                "kite_close": close_kite,
                "nse_close": nse[0] if nse else None,
                "diff_pct": pct,
                "nse_stored_at": _iso(nse[1]) if nse else None,
                "kite_changed_after_nse": changed,
            }
        )
    counts = Counter(r["state"] for r in rows)
    return {
        "session": day.isoformat(),
        "read_only": True,
        "display_only": True,
        "tolerance_pct": tolerance * 100,
        "generated_at": _iso(now),
        "counts": {k: counts.get(k, 0) for k in ("agree", "disagree", "unknown")},
        "reasons": dict(Counter(r["code"] for r in rows)),
        "total": len(rows),
        "truncated": len(rows) > MAX_ROWS,
        "rows": rows[:MAX_ROWS],
        "message": "Kite is the price reference; the NSE file is a cross-check only. Unknown means the two sides cannot be shown to be the same thing."
        if rows
        else MESSAGE_EMPTY,
        "not_measured": NOT_MEASURED,
    }
