"""Groww Tracker report (#688): realized profit on the owner's actual Groww sales, by period, with estimated
charges. Computed on the fly from stored rows; nothing is written and nothing places or changes an order.

Cost basis (one method, FIFO with an average-cost fallback)
- For each stock (ISIN) all stored delivery fills are read oldest first. Each buy fill is a lot. Each sell
  fill takes its shares from the oldest lots first (first in, first out). A sale that spans lots, or lots
  bought at different prices, is split into one slice per lot.
- Shares a sale needs that no stored buy fill covers (bought before the first stored fill, or before an
  imported history) are costed at the average buy price the tracker saved with that sale
  (`UserWatchlistSale.entry_price`). Those slices are labelled "average cost".
- A sale with no usable cost is "pending": it is listed but left out of every total.
- Realized profit of a slice = (sell price - cost) x shares. Gross = sum of slices.
- Net = gross - estimated charges: this sale's sell-side charges + the buy-side charges of the lots it used
  (per share, so a partial exit carries only its share). A slice costed at the average has no known buy-side
  charges: the sale is flagged "incomplete" and the charge total says so.
- A sale belongs to the period of its SALE execution date in IST, not the buy date.
Known limit: shares held from before the first stored fill are not tracked as a lot, so a later sale after a
newer buy takes the newer lot first.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.groww import SIDE_BUY, SIDE_SELL, GrowwFill
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
from swing_trade_ml.services.groww import charges as ch
from swing_trade_ml.services.groww import recommendation

LINKED, UNLINKED, UNRESOLVED = "linked", "unlinked", "unresolved"
LINK_STATES = (LINKED, UNLINKED, UNRESOLVED)
PERIODS = ("7d", "30d", "quarter", "custom")
_EPS = 1e-9
ESTIMATED = "estimated"  # no broker-verified charge source exists yet


def _research(db: Session, item) -> dict:
    return recommendation.research_label(
        db, item.rec_brain_decision_id if item else None, item.rec_signal_id if item else None
    )


def link_state(rec_state: str | None) -> str:
    """Whether a trade followed one of the app's ideas. One place to switch to #687's per-fill field."""
    return {"followed": LINKED, "own_pick": UNLINKED}.get(rec_state or "", UNRESOLVED)


def resolve_period(
    key: str, today: date, start: date | None = None, end: date | None = None
) -> tuple[date, date]:
    if key == "7d":
        return today - timedelta(days=6), today
    if key == "30d":
        return today - timedelta(days=29), today
    if key == "quarter":
        first_month = 3 * ((today.month - 1) // 3) + 1
        return date(today.year, first_month, 1), today
    if key == "custom" and start is not None and end is not None and start <= end:
        return start, end
    raise ValueError("bad period")


def fifo_allocate(legs: Sequence[dict], average_cost: dict[str, float | None]) -> dict[str, dict]:
    """Per sell leg id: {"slices": [{qty, cost, buy_id|None, buy_date|None}], "unknown": shares with no cost}.

    `legs` are dicts with id, side, qty, price, date, oldest first. `average_cost` is the fallback price per
    sell leg id (None when unknown)."""
    lots: list[list] = []  # [left, price, id, date]
    out: dict[str, dict] = {}
    for leg in legs:
        if leg["side"] == SIDE_BUY:
            lots.append([leg["qty"], leg["price"], leg["id"], leg["date"]])
            continue
        need = leg["qty"]
        slices: list[dict] = []
        for lot in lots:
            if need <= _EPS:
                break
            if lot[0] <= _EPS:
                continue
            take = min(lot[0], need)
            lot[0] -= take
            need -= take
            slices.append({"qty": take, "cost": lot[1], "buy_id": lot[2], "buy_date": lot[3]})
        unknown = 0.0
        avg = average_cost.get(leg["id"])
        if need > _EPS:
            if avg is not None:
                slices.append({"qty": need, "cost": avg, "buy_id": None, "buy_date": None})
            else:
                unknown = need
        out[leg["id"]] = {"slices": slices, "unknown": unknown}
    return out


def _r(x: float) -> float:
    return round(x + 0.0, 2)


def _leg(f: GrowwFill) -> dict:
    return {
        "id": f"f{f.id}",
        "order_id": f.groww_order_id,
        "isin": f.isin,
        "side": f.side,
        "qty": float(f.quantity),
        "price": float(f.price),
        "date": f.trade_date,
        "at": f.traded_at,
        "trade_id": f.groww_trade_id,
        "fill": f,
    }


def _trade(leg: dict, alloc: dict, charge_map: dict, legs_by_id: dict, meta: dict) -> dict:
    """One sale as a report row. Every number is rounded once here so rows add up to the cards."""
    sell_price = leg["price"]
    base = {
        **meta,
        "sold_on": leg["date"].isoformat(),
        "quantity": leg["qty"],
        "sell_price": sell_price,
        "trade_id": leg.get("trade_id"),
    }
    if alloc["unknown"] > _EPS or not alloc["slices"]:
        return {
            **base,
            "status": "pending",
            "pending_reason": "No buy price is known for these shares yet, so no profit is shown.",
            "gross": None,
            "charges": None,
            "net": None,
            "slices": [],
            "fills": [],
        }
    sell_c = {k: charge_map[leg["id"]][k] for k in ch.PARTS}
    incomplete = False
    buy_c = dict.fromkeys(ch.PARTS, 0.0)
    slices_out = []
    gross = 0.0
    fills = [
        {
            "kind": "sell",
            "trade_id": leg.get("trade_id"),
            "date": leg["date"].isoformat(),
            "qty": leg["qty"],
            "price": sell_price,
        }
    ]
    for s in alloc["slices"]:
        g = (sell_price - s["cost"]) * s["qty"]
        gross += g
        method = "fifo"
        if s["buy_id"] is None:
            method = "average"
            incomplete = True
        else:
            b = legs_by_id[s["buy_id"]]
            share = s["qty"] / b["qty"]
            for k in ch.PARTS:
                buy_c[k] += charge_map[b["id"]][k] * share
            fills.append(
                {
                    "kind": "buy",
                    "trade_id": b.get("trade_id"),
                    "date": b["date"].isoformat(),
                    "qty": s["qty"],
                    "price": s["cost"],
                }
            )
        slices_out.append(
            {
                "qty": s["qty"],
                "cost": s["cost"],
                "bought_on": s["buy_date"].isoformat() if s["buy_date"] else None,
                "method": method,
                "gross": _r(g),
            }
        )
    parts = {k: _r(sell_c[k] + buy_c[k]) for k in ch.PARTS}
    total_c = _r(sum(parts.values()))
    gross_r = _r(sum(s["gross"] for s in slices_out))
    return {
        **base,
        "status": "closed",
        "pending_reason": None,
        "gross": gross_r,
        "charges": {
            **parts,
            "total": total_c,
            "kind": ESTIMATED,
            "complete": not incomplete,
            "note": "Buying charges before the first stored trade are not included." if incomplete else None,
        },
        "net": _r(gross_r - total_c),
        "slices": slices_out,
        "fills": fills,
        "cost_method": "average"
        if all(s["method"] == "average" for s in slices_out)
        else ("mixed" if incomplete else "fifo"),
    }


def _coverage(db: Session, start: date, end: date, has_manual: bool) -> dict:
    first = db.scalar(
        select(GrowwFill.trade_date).where(GrowwFill.product == "CNC").order_by(GrowwFill.trade_date).limit(1)
    )
    if first is None:
        state, note = "empty", "No Groww trades are stored yet, so there is nothing to report."
    elif first > start:
        state = "partial"
        note = (
            f"Trades are stored from {first.isoformat()}. Anything you sold before that date is not here "
            "unless older history is imported."
        )
    else:
        state, note = "full", "Every day in this period is covered by stored Groww trades."
    return {
        "state": state,
        "start": first.isoformat() if first else None,
        "note": note,
        "manual_sales_included": has_manual,
    }


def build_report(
    db: Session, *, user_id: int, start: date, end: date, link: str | None = None, period_key: str = "custom"
) -> dict:
    sells = list(
        db.scalars(
            select(GrowwFill)
            .where(
                GrowwFill.side == SIDE_SELL,
                GrowwFill.product == "CNC",
                GrowwFill.trade_date >= start,
                GrowwFill.trade_date <= end,
            )
            .order_by(GrowwFill.traded_at, GrowwFill.id)
        )
    )
    isins = {f.isin for f in sells}
    all_fills = (
        list(
            db.scalars(
                select(GrowwFill)
                .where(GrowwFill.isin.in_(isins), GrowwFill.product == "CNC", GrowwFill.trade_date <= end)
                .order_by(GrowwFill.traded_at, GrowwFill.id)
            )
        )
        if isins
        else []
    )
    sale_ids = {f.sale_id for f in all_fills if f.sale_id}
    sales = (
        {s.id: s for s in db.scalars(select(UserWatchlistSale).where(UserWatchlistSale.id.in_(sale_ids)))}
        if sale_ids
        else {}
    )
    items = {
        i.id: i for i in db.scalars(select(UserWatchlistItem).where(UserWatchlistItem.user_id == user_id))
    }
    trades: list[dict] = []
    sell_ids = {f.id for f in sells}
    for isin in sorted(isins):
        legs = [_leg(f) for f in all_fills if f.isin == isin]
        cmap = ch.leg_charges(legs)
        avg = {
            x["id"]: (float(sales[x["fill"].sale_id].entry_price) if x["fill"].sale_id in sales else None)
            for x in legs
            if x["side"] == SIDE_SELL
        }
        alloc = fifo_allocate(legs, avg)
        by_id = {x["id"]: x for x in legs}
        for leg in legs:
            f = leg["fill"]
            if leg["side"] != SIDE_SELL or f.id not in sell_ids:
                continue
            item = items.get(f.item_id) if f.item_id else None
            meta = {
                "key": leg["id"],
                "symbol": (item.symbol if item else None) or f.trading_symbol or isin,
                "isin": isin,
                "source": "groww_fill",
                "link_state": link_state(item.rec_state if item else None),
                **_research(db, item),
            }
            trades.append(_trade(leg, alloc[leg["id"]], cmap, by_id, meta))
    # Sales the owner recorded by hand (no Groww fill behind them): average cost, sell-side charges only.
    linked_sale_ids = set(db.scalars(select(GrowwFill.sale_id).where(GrowwFill.sale_id.is_not(None))))
    manual = list(
        db.scalars(
            select(UserWatchlistSale).where(
                UserWatchlistSale.user_id == user_id,
                UserWatchlistSale.sold_on >= start,
                UserWatchlistSale.sold_on <= end,
            )
        )
    )
    manual = [m for m in manual if m.id not in linked_sale_ids and m.quantity]
    for m in manual:
        leg = {
            "id": f"m{m.id}",
            "order_id": f"manual-{m.id}",
            "isin": m.symbol,
            "side": SIDE_SELL,
            "qty": float(m.quantity),
            "price": float(m.sell_price),
            "date": m.sold_on,
            "trade_id": None,
        }
        cmap = ch.leg_charges([leg])
        item = db.scalar(
            select(UserWatchlistItem)
            .where(UserWatchlistItem.user_id == user_id, UserWatchlistItem.symbol == m.symbol)
            .order_by(UserWatchlistItem.id.desc())
            .limit(1)
        )
        alloc = fifo_allocate([leg], {leg["id"]: float(m.entry_price)})
        meta = {
            "key": leg["id"],
            "symbol": m.symbol,
            "isin": None,
            "source": "recorded_by_hand",
            "link_state": link_state(item.rec_state if item else None),
            **_research(db, item),
        }
        trades.append(_trade(leg, alloc[leg["id"]], cmap, {}, meta))
    trades.sort(key=lambda t: (t["sold_on"], t["key"]), reverse=True)

    counts = {s: sum(1 for t in trades if t["link_state"] == s) for s in LINK_STATES}
    shown = [t for t in trades if link in (None, "", "all") or t["link_state"] == link]
    closed = [t for t in shown if t["status"] == "closed"]
    pending = [t for t in shown if t["status"] == "pending"]
    gross = _r(sum(t["gross"] for t in closed))
    charges_total = _r(sum(t["charges"]["total"] for t in closed))
    parts = {k: _r(sum(t["charges"][k] for t in closed)) for k in ch.PARTS}
    return {
        "period": {
            "key": period_key,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "date_basis": "Sale date (IST). Open profit uses the latest close.",
        },
        "coverage": _coverage(db, start, end, bool(manual)),
        "link_filter": link or "all",
        "counts": counts,
        "summary": {
            "trades": len(closed),
            "pending": len(pending),
            "gross": gross,
            "charges": charges_total,
            "charge_parts": parts,
            "net": _r(gross - charges_total),
            "charges_kind": ESTIMATED,
            "charges_complete": all(t["charges"]["complete"] for t in closed),
        },
        "schedule": {
            "source_url": ch.SOURCE_URL,
            "checked_on": ch.CHECKED_ON.isoformat(),
            "effective_from": None,
            "kind": ESTIMATED,
            "unverified": list(ch.UNVERIFIED),
        },
        "trades": shown,
    }
