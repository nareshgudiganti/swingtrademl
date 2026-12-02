"""Late and corrected daily candles, for the admin screen (#565, requirements #282 G10 / A2).

Read-only. The ingestion writer already records when each bar first arrived (`candle_arrivals`) and
every overwrite of a stored bar (`candle_corrections`); this only reads them back so a person can see
them. It changes no candle, feature, score or decision.

"Late" here is a display rule only: a bar first received after the next trading session opened (09:15 IST on
the next trading day), so it could not have been used before that morning's decisions. History
downloaded for a newly added stock counts as late too, which is true: it was not on file in time.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.bar_freshness import (
    Bar,
    bar_due_by,
    bar_problems,
    coverage,
    due_session,
    expected_session,
)
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection, Instrument

DEFAULT_DAYS = 30
MAX_ROWS = 200
LATE_RULE = "A day's price bar is late when it first reached us after 09:15 IST on the next trading day."
UNKNOWN_NOTE = "Bars stored before arrival times were recorded have no arrival time, so they are not listed."
TIMING_NOTE = (
    "When our downloads first saw each day's bars, not the provider's publication time: the scheduled "
    "download runs at 15:40 IST on trading days (plus manual refreshes), so a bar the provider publishes "
    "later is only seen at the next download. Each session is grouped by its first bar to arrive."
)
BUCKETS = ("same_day", "before_next_open", "after_next_open")


def _day(ts: datetime) -> date:
    return ts.astimezone(IST).date()


def _iso(dt: datetime) -> str:
    return dt.astimezone(IST).isoformat()


# When a bar had to be on file: the next session's open (the one freshness contract, core/bar_freshness).
due_by = bar_due_by


def _bucket(bar_day: date, received_at: datetime) -> str:
    if received_at.astimezone(IST).date() == bar_day:
        return "same_day"
    return "before_next_open" if received_at <= due_by(bar_day) else "after_next_open"


def arrival_timing(rows: Iterable[tuple[datetime, datetime]]) -> dict[str, Any]:
    """Measured, not assumed (#316): per session, how many bars first reached us the same day, before the next
    open, or after it, and when the first one did. `rows`: (bar ts, received_at) for daily bars."""
    sessions: dict[date, dict[str, Any]] = {}
    for ts, received in rows:
        day = _day(ts)
        s = sessions.setdefault(day, {"first": received, **dict.fromkeys(BUCKETS, 0)})
        s[_bucket(day, received)] += 1
        s["first"] = min(s["first"], received)
    out = []
    firsts = dict.fromkeys(BUCKETS, 0)
    for day in sorted(sessions, reverse=True):
        s = sessions[day]
        first_bucket = _bucket(day, s["first"])
        firsts[first_bucket] += 1
        out.append(
            {
                "day": day.isoformat(),
                "first_received": _iso(s["first"]),
                "first_bucket": first_bucket,
                **{b: s[b] for b in BUCKETS},
            }
        )
    return {"note": TIMING_NOTE, "first_bucket_counts": firsts, "sessions": out}


def watchlist_coverage(db: Session, now: datetime) -> dict[str, Any]:
    """Each watchlisted listing's newest daily bar, judged by the one freshness contract: current, awaiting,
    stale, incomplete (broken prices) or missing, plus a market-wide gap when no stock has the newest overdue
    session. Keyed by instrument, so two listings of one symbol are never merged."""
    newest = (
        select(Candle.instrument_id, func.max(Candle.ts).label("ts"))
        .where(Candle.interval == "day")
        .group_by(Candle.instrument_id)
        .subquery()
    )
    rows = db.execute(
        select(Instrument.id, Instrument.tradingsymbol, Candle)
        .outerjoin(newest, newest.c.instrument_id == Instrument.id)
        .outerjoin(
            Candle,
            and_(Candle.instrument_id == Instrument.id, Candle.interval == "day", Candle.ts == newest.c.ts),
        )
        .where(Instrument.is_watchlisted.is_(True))
    ).all()
    symbols = {iid: sym for iid, sym, _ in rows}
    latest = {iid: _day(c.ts) if c else None for iid, _, c in rows}
    problems = {
        iid: bar_problems(Bar(_day(c.ts), c.open, c.high, c.low, c.close, c.volume))
        for iid, _, c in rows
        if c
    }
    cov = coverage(latest, now, problems=problems)
    order = {"missing": 0, "stale": 1, "incomplete": 2, "awaiting": 3, "current": 4}
    stocks = sorted(
        ({"symbol": symbols[iid], **r.to_dict()} for iid, r in cov.results.items()),
        key=lambda r: (order[r["status"]], r["symbol"]),
    )
    return {
        "expected_session": expected_session(now).isoformat(),
        "due_session": due_session(now).isoformat(),
        "counts": cov.counts,
        "market_wide_gap": cov.market_wide_gap.isoformat() if cov.market_wide_gap else None,
        "note": cov.note,
        "stocks": stocks,
    }


def build_candle_log(db: Session, *, now: datetime | None = None, days: int = DEFAULT_DAYS) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    late: list[dict[str, Any]] = []
    arrivals = db.execute(
        select(CandleArrival, Instrument.tradingsymbol)
        .join(Instrument, Instrument.id == CandleArrival.instrument_id)
        .where(CandleArrival.interval == "day", CandleArrival.ts >= since)
        .order_by(CandleArrival.ts.desc(), Instrument.tradingsymbol)
    ).all()
    timing = arrival_timing((arr.ts, arr.received_at) for arr, _ in arrivals)
    for arr, symbol in arrivals:
        bar_day = _day(arr.ts)
        due = due_by(bar_day)
        if arr.received_at > due:
            late.append(
                {
                    "symbol": symbol,
                    "day": bar_day.isoformat(),
                    "due_by": due.isoformat(),
                    "received_at": _iso(arr.received_at),
                    "late_by_hours": round((arr.received_at - due).total_seconds() / 3600, 1),
                }
            )
    corrections = [
        {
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
            .where(CandleCorrection.interval == "day", CandleCorrection.corrected_at >= since)
            .order_by(CandleCorrection.corrected_at.desc(), Instrument.tradingsymbol)
            .limit(MAX_ROWS)
        ).all()
    ]
    return {
        "window_days": days,
        "late_rule": LATE_RULE,
        "unknown_note": UNKNOWN_NOTE,
        "late_total": len(late),
        "late": late[:MAX_ROWS],
        "corrections": corrections,
        "arrival_timing": timing,
        "coverage": watchlist_coverage(db, now),
    }
