# ruff: noqa: E501 (long explanatory lines)
"""Delivery, bulk/block deals and FII/DII flows for one stock's profile (#390, INT-03 item 6). Read only.

Reads only what `services/market_feeds.py` already stores, through the same tables the brain's `DatedReader` reads
(ordinary EQ series for delivery). No new feed, nothing computed beyond a sum and a mean of the rows shown.

* delivery: stock-level, the stock's own delivery % per session (last 10 sessions on file).
* deals: stock-level, bulk and block deals in this stock over the last 14 calendar days.
* institutional: MARKET-LEVEL (FII/DII net rupee crore for the whole market, not this stock), last 5 days.

Point in time: a row counts only if its trade date is on or before the last closed session (`as_of`) and it was
stored at or before the read time. A feed with no row for the stock (or at all) is an explicit "missing" block with
an empty list, never a zero. A feed whose newest row is more than 5 calendar days before `as_of` is marked "stale".
Writes nothing.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.feeds import BlockDeal, DailyDelivery, InstitutionalFlow

DELIVERY_ROWS = 10
DEAL_DAYS = 14
DEAL_ROWS = 10
FLOW_DAYS = 5
STALE_DAYS = 5
LEVEL_STOCK = "stock"
LEVEL_MARKET = "market"


def _state(rows_found: bool, newest: date | None, as_of: date) -> str:
    if not rows_found or newest is None:
        return "missing"
    return "stale" if (as_of - newest).days > STALE_DAYS else "available"


def _delivery(db: Session, symbol: str, as_of: date, known_at: datetime) -> dict[str, Any]:
    rows = db.execute(
        select(DailyDelivery.trade_date, DailyDelivery.delivery_pct)
        .where(
            DailyDelivery.symbol == symbol,
            DailyDelivery.series == "EQ",
            DailyDelivery.trade_date <= as_of,
            DailyDelivery.created_at <= known_at,
            DailyDelivery.delivery_pct.is_not(None),
        )
        .order_by(DailyDelivery.trade_date.desc())
        .limit(DELIVERY_ROWS)
    ).all()
    days = [{"date": d.isoformat(), "delivery_pct": float(p)} for d, p in rows]
    return {
        "level": LEVEL_STOCK,
        "status": _state(bool(rows), rows[0][0] if rows else None, as_of),
        "latest": days[0] if days else None,
        "average_pct": round(sum(x["delivery_pct"] for x in days) / len(days), 2) if days else None,
        "sessions": days,
        "label": "Share of this stock's traded shares that were taken into demat accounts, per session (NSE, ordinary series).",
    }


def _deals(db: Session, symbol: str, as_of: date, known_at: datetime) -> dict[str, Any]:
    rows = (
        db.execute(
            select(BlockDeal)
            .where(
                BlockDeal.symbol == symbol,
                BlockDeal.trade_date <= as_of,
                BlockDeal.trade_date > as_of - timedelta(days=DEAL_DAYS),
                BlockDeal.created_at <= known_at,
            )
            .order_by(BlockDeal.trade_date.desc(), BlockDeal.id.desc())
        )
        .scalars()
        .all()
    )
    sign = {"BUY": 1, "SELL": -1}
    return {
        "level": LEVEL_STOCK,
        # A stock with no deals is normal; the feed itself is judged by `feed_status`, so this is "none", not "missing".
        "status": "available" if rows else "none_in_window",
        "window_days": DEAL_DAYS,
        "count": len(rows),
        "net_quantity": sum(sign.get(r.side, 0) * int(r.quantity) for r in rows),
        "deals": [
            {
                "date": r.trade_date.isoformat(),
                "kind": r.kind,
                "client": r.client_name,
                "side": r.side,
                "quantity": int(r.quantity),
                "price": float(r.price),
            }
            for r in rows[:DEAL_ROWS]
        ],
        "label": "Bulk and block deals in this stock reported by NSE (named buyers and sellers).",
    }


def _deal_feed(db: Session, as_of: date, known_at: datetime) -> str:
    newest = db.execute(
        select(BlockDeal.trade_date)
        .where(BlockDeal.trade_date <= as_of, BlockDeal.created_at <= known_at)
        .order_by(BlockDeal.trade_date.desc())
        .limit(1)
    ).scalar_one_or_none()
    return _state(newest is not None, newest, as_of)


def _institutional(db: Session, as_of: date, known_at: datetime) -> dict[str, Any]:
    rows = (
        db.execute(
            select(InstitutionalFlow)
            .where(InstitutionalFlow.trade_date <= as_of, InstitutionalFlow.created_at <= known_at)
            .order_by(InstitutionalFlow.trade_date.desc(), InstitutionalFlow.category)
            .limit(FLOW_DAYS * 2)
        )
        .scalars()
        .all()
    )
    by_day: dict[date, dict[str, float]] = {}
    for r in rows:
        by_day.setdefault(r.trade_date, {})[r.category] = float(r.net_value)
    days = sorted(by_day, reverse=True)[:FLOW_DAYS]
    return {
        "level": LEVEL_MARKET,
        "status": _state(bool(days), days[0] if days else None, as_of),
        "days": [
            {"date": d.isoformat(), "fii_net_cr": by_day[d].get("FII"), "dii_net_cr": by_day[d].get("DII")}
            for d in days
        ],
        "label": "Whole-market net buying (+) or selling (-) by foreign (FII) and domestic (DII) institutions, in rupee crore. Not specific to this stock.",
    }


def block_for(db: Session, symbol: str | None, *, now: datetime, as_of: date) -> dict[str, Any]:
    """{delivery, deals, institutional} as of the last closed session `as_of`, rows stored by the read time `now`."""
    institutional = _institutional(db, as_of, now)
    if not symbol:
        missing = {"status": "no_symbol", "level": LEVEL_STOCK}
        return {
            "as_of": as_of.isoformat(),
            "delivery": missing,
            "deals": missing,
            "institutional": institutional,
        }
    deals = _deals(db, symbol, as_of, now)
    deals["feed_status"] = _deal_feed(db, as_of, now)
    return {
        "as_of": as_of.isoformat(),
        "delivery": _delivery(db, symbol, as_of, now),
        "deals": deals,
        "institutional": institutional,
    }
