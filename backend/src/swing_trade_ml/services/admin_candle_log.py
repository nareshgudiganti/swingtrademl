"""Late and corrected daily candles, for the admin screen (#565, requirements #282 G10 / A2).

Read-only. The ingestion writer already records when each bar first arrived (`candle_arrivals`) and
every overwrite of a stored bar (`candle_corrections`); this only reads them back so a person can see
them. It changes no candle, feature, score or decision.

"Late" here is a display rule only: a bar first received after the next trading session opened (09:15 IST on
the next trading day), so it could not have been used before that morning's decisions. Bars more than
7 days late (history for a new stock, a repair after an outage) are listed apart, grouped per stock.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST, next_trading_day
from swing_trade_ml.db.models.market import CandleArrival, CandleCorrection, Instrument

OPEN = time(9, 15)
DEFAULT_DAYS = 30
MAX_ROWS = 200
LATE_RULE = "A day's price bar is late when it first reached us after 09:15 IST on the next trading day."
# A daily bar is stamped at IST midnight; the earliest it can be due is the next day's 09:15 open.
EARLIEST_DUE = timedelta(hours=33, minutes=15)
HISTORY_AFTER = timedelta(days=7)
HISTORY_RULE = "Bars that reached us more than 7 days late are history loaded later, grouped per stock."
UNKNOWN_NOTE = "Bars stored before arrival times were recorded have no arrival time, so they are not listed."


def _day(ts: datetime) -> date:
    return ts.astimezone(IST).date()


def _iso(dt: datetime) -> str:
    return dt.astimezone(IST).isoformat()


def due_by(bar_day: date) -> datetime:
    """When a bar for `bar_day` had to be on file: the next trading session's open, in IST."""
    return datetime.combine(next_trading_day(bar_day), OPEN, tzinfo=IST)


def build_candle_log(db: Session, *, now: datetime | None = None, days: int = DEFAULT_DAYS) -> dict[str, Any]:
    """Bars that ARRIVED in the last `days` days late, and corrections MADE in that window.

    The window follows arrival time, so an old day's bar loaded today (a repair after an outage, a new stock)
    is still seen. Bars more than `HISTORY_AFTER` late are history loaded later: grouped per stock so they
    cannot crowd out bars that were late by hours."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    late: list[dict[str, Any]] = []
    history: dict[str, dict[str, Any]] = {}
    arrivals = db.execute(
        select(CandleArrival, Instrument.tradingsymbol)
        .join(Instrument, Instrument.id == CandleArrival.instrument_id)
        .where(
            CandleArrival.interval == "day",
            CandleArrival.received_at >= since,
            # never late before the next calendar day's open: drops on-time rows in the database
            CandleArrival.received_at > CandleArrival.ts + EARLIEST_DUE,
        )
        .order_by(CandleArrival.received_at.desc(), CandleArrival.ts.desc(), Instrument.tradingsymbol)
    ).all()
    for arr, symbol in arrivals:
        bar_day = _day(arr.ts)
        due = due_by(bar_day)
        if arr.received_at <= due:
            continue
        if arr.received_at - due > HISTORY_AFTER:
            h = history.setdefault(
                symbol,
                {
                    "symbol": symbol,
                    "bars": 0,
                    "first_day": bar_day,
                    "last_day": bar_day,
                    "received_at": arr.received_at,
                },
            )
            h["bars"] += 1
            h["first_day"] = min(h["first_day"], bar_day)
            h["last_day"] = max(h["last_day"], bar_day)
            h["received_at"] = max(h["received_at"], arr.received_at)
            continue
        late.append(
            {
                "symbol": symbol,
                "day": bar_day.isoformat(),
                "due_by": due.isoformat(),
                "received_at": _iso(arr.received_at),
                "late_by_hours": round((arr.received_at - due).total_seconds() / 3600, 1),
            }
        )
    in_window = (CandleCorrection.interval == "day", CandleCorrection.corrected_at >= since)
    corrections_total = db.execute(
        select(func.count()).select_from(CandleCorrection).where(*in_window)
    ).scalar_one()
    corrections = [
        {
            "id": c.id,
            "symbol": symbol,
            "day": _day(c.ts).isoformat(),
            "corrected_at": _iso(c.corrected_at),
            "old_close": c.old_close,
            "new_close": c.new_close,
            "close_change_pct": round(c.new_close / c.old_close - 1, 4) if c.old_close else None,
            "old_volume": c.old_volume,
            "new_volume": c.new_volume,
        }
        for c, symbol in db.execute(
            select(CandleCorrection, Instrument.tradingsymbol)
            .join(Instrument, Instrument.id == CandleCorrection.instrument_id)
            .where(*in_window)
            .order_by(CandleCorrection.corrected_at.desc(), Instrument.tradingsymbol)
            .limit(MAX_ROWS)
        ).all()
    ]
    return {
        "window_days": days,
        "late_rule": LATE_RULE,
        "history_rule": HISTORY_RULE,
        "unknown_note": UNKNOWN_NOTE,
        "late_total": len(late),
        "late": late[:MAX_ROWS],
        "history_loaded_later": [
            {
                **h,
                "first_day": h["first_day"].isoformat(),
                "last_day": h["last_day"].isoformat(),
                "received_at": _iso(h["received_at"]),
            }
            for h in sorted(history.values(), key=lambda h: h["received_at"], reverse=True)
        ],
        "corrections_total": corrections_total,
        "corrections": corrections,
    }
