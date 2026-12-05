"""Groww fills (#630): store each executed fill once, work out which fills the holdings snapshot does not show
yet, and turn each sell fill into one sale record.

Display/tracking only. Nothing here places or changes an order, and nothing in trading, sizing, exits or the
bot's Brain run reads these rows. None of these functions commit; the caller does.

Why fills are needed: Groww's holdings list keeps a stock sold today until the sale settles (the next working
day), while the Groww app hides it at once. The day's fills say what changed; the holdings say what has
settled. Shown quantity = holdings + the fills the holdings do not show yet (`not_yet_in_holdings`).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.base import utcnow
from swing_trade_ml.db.models.groww import (
    FILL_SOURCE_API,
    FILL_SOURCE_IMPORT,
    SIDE_BUY,
    SIDE_SELL,
    SYNC_COMPLETE,
    GrowwFill,
    GrowwHolding,
    GrowwSync,
)
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
from swing_trade_ml.services.groww import security as groww_security

PRODUCT_DELIVERY = "CNC"
EXECUTED = "EXECUTED"
LOOKBACK_DAYS = 7  # fills older than this are taken as settled
_EPS = 1e-9


# --- pure ---------------------------------------------------------------------------------------------------


def _signed(side: str, qty: float) -> float | None:
    if not isinstance(qty, (int, float)) or not math.isfinite(qty) or qty <= 0:
        return None
    if side == SIDE_BUY:
        return float(qty)
    if side == SIDE_SELL:
        return -float(qty)
    return None


def not_yet_in_holdings(fills: Sequence[tuple[str, float]], *, base: float, holding_now: float) -> float:
    """Signed shares of `fills` (oldest first) that `holding_now` does not show yet.

    `base` is the holdings quantity before the first fill. Walking forward, a sell counts as shown once the
    holdings are at or below what it leaves, a buy once they are at or above. The first fill not shown and
    every later one are returned (first in, first out): settlement never skips an earlier trade."""
    expected = float(base)
    missing = 0.0
    behind = False
    for side, qty in fills:
        signed = _signed(side, qty)
        if signed is None:
            continue
        expected += signed
        if not behind:
            shown = holding_now <= expected + _EPS if signed < 0 else holding_now >= expected - _EPS
            if shown:
                continue
            behind = True
        missing += signed
    return missing


# --- parsing and storing ------------------------------------------------------------------------------------


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _pos(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def _ist_time(value: Any) -> datetime | None:
    """Groww sends exchange times without a zone ("2026-12-04T10:07:38"); they are IST."""
    text = _text(value)
    if text is None:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.replace(tzinfo=IST) if parsed.tzinfo is None else parsed


def parse_fill(raw: Any) -> dict | None:
    """One trade-list row as stored values, or None when it is not a usable executed fill."""
    if not isinstance(raw, dict):
        return None
    status = _text(raw.get("trade_status"))
    if status is not None and status.upper() != EXECUTED:
        return None
    trade_id = _text(raw.get("groww_trade_id"))
    order_id = _text(raw.get("groww_order_id"))
    isin = _text(raw.get("isin"))
    side = (_text(raw.get("transaction_type")) or "").upper()
    qty = _pos(raw.get("quantity"))
    price = _pos(raw.get("price"))
    traded_at = _ist_time(raw.get("trade_date_time")) or _ist_time(raw.get("created_at"))
    if None in (trade_id, order_id, isin, qty, price, traded_at) or side not in (SIDE_BUY, SIDE_SELL):
        return None
    return {
        "groww_trade_id": trade_id,
        "groww_order_id": order_id,
        "isin": isin,
        "trading_symbol": _text(raw.get("trading_symbol")),
        "side": side,
        "product": (_text(raw.get("product")) or "").upper() or None,
        "quantity": qty,
        "price": price,
        "traded_at": traded_at,
        "trade_date": traded_at.astimezone(IST).date(),
    }


IMPORT_KEY_PREFIX = "imp:"
TIME_MATCH_SECONDS = 60  # a report's time may be rounded to the minute


def same_execution_filter(values: dict):
    """Rows of the ledger that are the same execution as `values` (isin, side, quantity, price and time), for
    a report row that carries no broker trade id: the same second (a minute apart at most when the report
    shows the time), or the same day when the report gives only a date."""
    base = [
        GrowwFill.isin == values["isin"],
        GrowwFill.side == values["side"],
        GrowwFill.quantity == values["quantity"],
        GrowwFill.price == values["price"],
    ]
    if values.get("time_known", True):
        slack = timedelta(seconds=TIME_MATCH_SECONDS)
        return [
            *base,
            GrowwFill.traded_at >= values["traded_at"] - slack,
            GrowwFill.traded_at <= values["traded_at"] + slack,
        ]
    return [*base, GrowwFill.trade_date == values["trade_date"]]


def _adopt_import_row(db: Session, sync_id: int | None, values: dict) -> bool:
    """A live fill whose execution a keyless report row already stored: that row takes the real trade id and
    becomes a live-captured fill, so the same execution is never counted twice."""
    row = db.scalar(
        select(GrowwFill)
        .where(
            GrowwFill.source == FILL_SOURCE_IMPORT,
            GrowwFill.groww_trade_id.like(f"{IMPORT_KEY_PREFIX}%"),
            *same_execution_filter(values),
        )
        .order_by(GrowwFill.id)
        .limit(1)
    )
    if row is None:
        return False
    row.groww_trade_id = values["groww_trade_id"]
    row.groww_order_id = values["groww_order_id"]
    row.traded_at = values["traded_at"]
    row.trade_date = values["trade_date"]
    row.time_known = True
    row.product = values["product"] or row.product
    row.source = FILL_SOURCE_API
    row.first_sync_id = sync_id
    return True


def store_fills(db: Session, sync_id: int | None, raw_fills: Iterable[Any]) -> int:
    """Insert fills not seen before; a fill already stored is left exactly as it is. Returns new fills.

    A fill a report import stored earlier (same trade id, or a keyless row for the same execution) is taken
    over as a live fill instead of being added a second time (#687)."""
    added = 0
    for raw in raw_fills:
        values = parse_fill(raw)
        if values is None:
            continue
        # RETURNING, not rowcount: the driver reports -1 for an insert with ON CONFLICT DO NOTHING.
        known = db.scalar(select(GrowwFill).where(GrowwFill.groww_trade_id == values["groww_trade_id"]))
        if known is not None:
            if known.source == FILL_SOURCE_IMPORT:
                known.source = FILL_SOURCE_API
                known.groww_order_id = values["groww_order_id"]
                known.traded_at = values["traded_at"]
                known.trade_date = values["trade_date"]
                known.time_known = True
                known.product = values["product"] or known.product
                known.first_sync_id = sync_id
                added += 1
            continue
        if _adopt_import_row(db, sync_id, values):
            added += 1
            continue
        security_id = groww_security.security_for_groww(db, isin=values["isin"])
        new_id = db.scalar(
            pg_insert(GrowwFill)
            .values(first_sync_id=sync_id, security_id=security_id, **values)
            .on_conflict_do_nothing(constraint="uq_groww_fills_trade_id")
            .returning(GrowwFill.id)
        )
        added += new_id is not None
    return added


# --- holdings vs fills --------------------------------------------------------------------------------------


def _recent_fills(db: Session, isin: str, today: date) -> list[GrowwFill]:
    return list(
        db.scalars(
            select(GrowwFill)
            .where(
                GrowwFill.isin == isin,
                GrowwFill.source
                == FILL_SOURCE_API,  # a report's backfilled trades never move today's shown shares
                GrowwFill.product == PRODUCT_DELIVERY,
                GrowwFill.trade_date >= today - timedelta(days=LOOKBACK_DAYS),
            )
            .order_by(GrowwFill.traded_at, GrowwFill.id)
        )
    )


def _snapshot_qty(db: Session, sync: GrowwSync, isin: str) -> tuple[float, float]:
    """(quantity, T1 quantity) of `isin` in a complete sync; absent from a complete sync means 0."""
    row = db.scalar(
        select(GrowwHolding).where(GrowwHolding.sync_id == sync.id, GrowwHolding.isin == isin).limit(1)
    )
    if row is None or row.quantity is None:
        return 0.0, 0.0
    t1 = (row.extra or {}).get("t1_quantity")
    t1 = float(t1) if isinstance(t1, (int, float)) and not isinstance(t1, bool) and math.isfinite(t1) else 0.0
    return float(row.quantity), max(0.0, t1)


def _base(db: Session, isin: str, first: GrowwFill) -> float | None:
    """Holdings before the first fill; None when the first snapshot is from a later day (fill already in)."""
    before = db.scalar(
        select(GrowwSync)
        .where(GrowwSync.status == SYNC_COMPLETE, GrowwSync.started_at < first.traded_at)
        .order_by(GrowwSync.started_at.desc(), GrowwSync.id.desc())
        .limit(1)
    )
    if before is not None:
        return _snapshot_qty(db, before, isin)[0]
    after = db.scalar(
        select(GrowwSync)
        .where(GrowwSync.status == SYNC_COMPLETE, GrowwSync.started_at >= first.traded_at)
        .order_by(GrowwSync.started_at, GrowwSync.id)
        .limit(1)
    )
    if after is None or after.started_at.astimezone(IST).date() != first.trade_date:
        return None
    qty, t1 = _snapshot_qty(db, after, isin)
    # A sale never settles on its own trade day, so the same-day snapshot still holds the shares. A buy may
    # already be listed as T1 shares: take those off to get what was held before it.
    return qty if first.side == SIDE_SELL else max(0.0, qty - t1)


def pending_fills(db: Session, isin: str, holding_now: float, today: date) -> tuple[float, list[GrowwFill]]:
    """(signed shares the holdings do not show yet, the recent fills looked at) for one ISIN."""
    fills = _recent_fills(db, isin, today)
    if not fills:
        return 0.0, []
    base = _base(db, isin, fills[0])
    if base is None:
        return 0.0, fills
    missing = not_yet_in_holdings([(f.side, f.quantity) for f in fills], base=base, holding_now=holding_now)
    return missing, fills


def shown_position(
    db: Session, isin: str, holding_qty: float, holding_avg: float | None, today: date
) -> tuple[float, float | None, list[GrowwFill]]:
    """(shown quantity, shown average buy price, recent fills). Unsettled buys are averaged in at their fill
    prices; unsettled sells leave the average as it is."""
    missing, fills = pending_fills(db, isin, holding_qty, today)
    qty = max(0.0, holding_qty + missing)
    avg = holding_avg
    if missing > _EPS:
        bought = 0.0
        cost = 0.0
        remaining = missing
        for f in reversed(fills):  # the newest buys are the ones not yet shown
            if remaining <= _EPS:
                break
            if f.side != SIDE_BUY:
                continue
            take = min(f.quantity, remaining)
            bought += take
            cost += take * f.price
            remaining -= take
        total = holding_qty + bought
        if total > _EPS and (holding_avg is not None or holding_qty <= _EPS):
            avg = (holding_qty * (holding_avg or 0.0) + cost) / total
    return qty, avg, fills


def first_buy_date(fills: Sequence[GrowwFill]) -> tuple[date, float] | None:
    """(trade date, price) of the earliest buy among recent fills, for a stock the tracker is about to add."""
    for f in fills:
        if f.side == SIDE_BUY:
            return f.trade_date, f.price
    return None


def buy_fill_isins(db: Session, today: date) -> set[str]:
    """ISINs with a recent delivery buy fill (a stock bought before Groww's holdings list shows it)."""
    return set(
        db.scalars(
            select(GrowwFill.isin).where(
                GrowwFill.side == SIDE_BUY,
                GrowwFill.source == FILL_SOURCE_API,
                GrowwFill.product == PRODUCT_DELIVERY,
                GrowwFill.trade_date >= today - timedelta(days=LOOKBACK_DAYS),
            )
        )
    )


# --- sales --------------------------------------------------------------------------------------------------


def record_sales(db: Session, *, user_id: int) -> int:
    """One sale record per delivery sell fill not used yet, for a stock the tracker follows by that ISIN.

    Sell price and date come from the fill; buy price and date from the tracker row (as they were before the
    sale: a re-buy later resets the row, the sale keeps the old values). Each fill is used once
    (`sale_id`)."""
    unused_sells = (
        select(GrowwFill)
        .where(GrowwFill.side == SIDE_SELL, GrowwFill.product == PRODUCT_DELIVERY)
        .where(
            GrowwFill.source == FILL_SOURCE_API
        )  # sales from reports are the reports work's (#688), not here
        .where(GrowwFill.sale_id.is_(None))
        .order_by(GrowwFill.traded_at, GrowwFill.id)
    )
    fills = db.scalars(unused_sells).all()
    made = 0
    for f in fills:
        item = db.scalar(
            select(UserWatchlistItem)
            .where(UserWatchlistItem.user_id == user_id)
            .where(UserWatchlistItem.groww_isin == f.isin)
            .order_by(UserWatchlistItem.id)
            .limit(1)
        )
        if item is None or item.buy_price is None:
            continue
        bought_on = item.added_at.astimezone(IST).date()
        sale = UserWatchlistSale(
            user_id=user_id,
            symbol=item.symbol,
            bought_on=min(bought_on, f.trade_date),
            entry_price=float(item.buy_price),
            entry_source="groww",
            quantity=f.quantity,
            sell_price=f.price,
            sold_on=f.trade_date,
            # Stamped now, after the quantity drop this refresh recorded: the pending count reads drops and
            # sales in time order, and the database's now() would be the start of the transaction (earlier).
            created_at=utcnow(),
        )
        db.add(sale)
        db.flush()
        f.sale_id = sale.id
        f.item_id = item.id
        made += 1
    return made
