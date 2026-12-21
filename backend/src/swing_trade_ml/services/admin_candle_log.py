"""Late and corrected daily candles, for the admin screen (#565, requirements #282 G10 / A2).

Read-only. The ingestion writer already records when each bar first arrived (`candle_arrivals`) and
every overwrite of a stored bar (`candle_corrections`); this only reads them back so a person can see
them. It changes no candle, feature, score or decision.

"Late" here is a display rule only: a bar first received after the next trading session opened (09:15 IST on
the next trading day), so it could not have been used before that morning's decisions. Bars more than
7 days late (history for a new stock, a repair after an outage) are listed apart, grouped per stock.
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
from swing_trade_ml.core.market_session import IST, previous_trading_day
from swing_trade_ml.db.models.market import Candle, CandleArrival, CandleCorrection, Instrument

DEFAULT_DAYS = 30
MAX_ROWS = 200
LATE_RULE = "A day's price bar is late when it first reached us after 09:15 IST on the next trading day."
# A daily bar is stamped at IST midnight; the earliest it can be due is the next day's 09:15 open.
EARLIEST_DUE = timedelta(hours=33, minutes=15)
HISTORY_AFTER = timedelta(days=7)
HISTORY_RULE = "Bars that reached us more than 7 days late are history loaded later, grouped per stock."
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


def correction_row(c: CandleCorrection, symbol: str) -> dict[str, Any]:
    """One recorded change of a stored daily bar, in the words of the admin Candle log.

    The one builder behind the admin log and the owner's per-stock line, so both word a change alike."""
    return {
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


STOCK_WINDOW_SESSIONS = 20
STOCK_LIST_LIMIT = 4  # three shown plus one more, so "more exist" is known; the true count has its own query


def stock_corrections(
    db: Session, symbol: str, *, session_day: date, known_by: datetime, sessions: int = STOCK_WINDOW_SESSIONS
) -> dict[str, Any]:
    """Changes recorded for one stock's daily bars, for the owner's stock profile (V2-M01-T05 slice 2).

    Two bounds, both in the SQL: KNOWN-AT (`corrected_at <= known_by`, the request time, so a change
    recorded later never shows) and EVENT DATE (the bar is one of the last `sessions` trading sessions up
    to `session_day`, counted with the shared trading clock, never a later day). NSE listing only. Returns
    the true count and up to `STOCK_LIST_LIMIT` rows, newest recorded first. Two statements in all."""
    first = session_day
    for _ in range(sessions - 1):
        first = previous_trading_day(first)
    start = datetime.combine(first, datetime.min.time(), tzinfo=IST)
    end = datetime.combine(session_day + timedelta(days=1), datetime.min.time(), tzinfo=IST)
    where = (
        Instrument.exchange == "NSE",
        Instrument.tradingsymbol == symbol.upper(),
        CandleCorrection.interval == "day",
        CandleCorrection.ts >= start,
        CandleCorrection.ts < end,
        CandleCorrection.corrected_at <= known_by,
    )
    count = db.execute(
        select(func.count())
        .select_from(CandleCorrection)
        .join(Instrument, Instrument.id == CandleCorrection.instrument_id)
        .where(*where)
    ).scalar_one()
    rows = [
        correction_row(c, sym)
        for c, sym in db.execute(
            select(CandleCorrection, Instrument.tradingsymbol)
            .join(Instrument, Instrument.id == CandleCorrection.instrument_id)
            .where(*where)
            .order_by(CandleCorrection.corrected_at.desc(), CandleCorrection.id.desc())
            .limit(STOCK_LIST_LIMIT)
        ).all()
    ]
    return {"count": count, "rows": rows}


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
        correction_row(c, symbol)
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
        # Own query: the late list keeps late rows only; the timing needs every arrival in the window.
        "arrival_timing": arrival_timing(
            db.execute(
                select(CandleArrival.ts, CandleArrival.received_at).where(
                    CandleArrival.interval == "day", CandleArrival.ts >= since
                )
            ).all()
        ),
        "coverage": watchlist_coverage(db, now),
    }
