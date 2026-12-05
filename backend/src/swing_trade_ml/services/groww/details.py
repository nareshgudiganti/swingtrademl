"""What Groww itself says about each holding (#715), for the stock popup: the latest complete sync's fields
and the trades the app has saved. Read only; the owner's tracker is the only caller."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.groww import SYNC_COMPLETE, GrowwFill, GrowwHolding, GrowwSync

QUANTITY_FIELDS = (
    "demat_free_quantity",
    "t1_quantity",
    "pledge_quantity",
    "repledge_quantity",
    "demat_locked_quantity",
    "groww_locked_quantity",
    "active_demat_transfer_quantity",
    "corporate_action_additional_quantity",
)
MAX_TRADES = 20


def for_isins(db: Session, isins: Iterable[str]) -> dict[str, dict]:
    """{isin: {symbol, quantity, average_price, <quantity fields>, exchanges, trades}} for the given ISINs."""
    wanted = [i for i in set(isins) if i]
    if not wanted:
        return {}
    sync_id = db.scalar(
        select(GrowwSync.id).where(GrowwSync.status == SYNC_COMPLETE).order_by(GrowwSync.id.desc()).limit(1)
    )
    out: dict[str, dict] = {}
    holdings = select(GrowwHolding).where(GrowwHolding.sync_id == sync_id, GrowwHolding.isin.in_(wanted))
    for h in db.scalars(holdings):
        extra = h.extra or {}
        exchanges = extra.get("tradable_exchanges")
        out[h.isin] = {
            "isin": h.isin,
            "symbol": h.trading_symbol,
            "quantity": h.quantity,
            "average_price": h.average_price,
            **{k: extra.get(k) for k in QUANTITY_FIELDS},
            "exchanges": [str(x) for x in exchanges] if isinstance(exchanges, list) else [],
            "trades": [],
        }
    fills = select(GrowwFill).where(GrowwFill.isin.in_(wanted)).order_by(GrowwFill.traded_at.desc())
    for f in db.scalars(fills):
        entry = out.get(f.isin)
        if entry is not None and len(entry["trades"]) < MAX_TRADES:
            entry["trades"].append(
                {
                    "side": f.side,
                    "quantity": f.quantity,
                    "price": f.price,
                    "at": f.traded_at.astimezone(IST).isoformat(),
                }
            )
    return out
