"""#685: compare what the tracker shows with Groww's own holdings, stock by stock. Read-only.

Groww's holdings list lags trades until settlement (next working day), so a difference can be honest:
today's fills explain it. Each row says which case it is, so the owner can tell a real gap from a timing one.
Nothing here writes; the owner acts in Groww.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.groww import (
    MATCH_CONFIRMED,
    SYNC_COMPLETE,
    GrowwHolding,
    GrowwSync,
)
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services.groww import fills as groww_fills

MATCH = "match"  # same shares and average buy as Groww
FILLS = "fills"  # differs from Groww's list only by today's fills, which settle next working day
CHECK = "check"  # a real difference: look at it
# Groww holds it, but it is not matched to an NSE stock, so the tracker cannot show it
UNMATCHED = "unmatched"

_QTY_EPS = 1e-6
_AVG_TOL = 0.005  # half a percent: Groww rounds averages


def _same_qty(a: float | None, b: float | None) -> bool:
    return abs((a or 0.0) - (b or 0.0)) <= _QTY_EPS


def _same_avg(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return True  # nothing to compare: not a difference by itself
    return abs(a - b) <= max(0.01, _AVG_TOL * abs(b))


def _shares(n: float) -> str:
    n = abs(n)
    word = "share" if n == 1 else "shares"
    return f"{n:g} {word}"


def compare(
    *,
    linked: bool,
    groww_qty: float,
    groww_avg: float | None,
    shown_qty: float,
    app_qty: float | None,
    app_avg: float | None,
) -> tuple[str, str]:
    """(status, plain-English note) for one stock. `shown_qty` = Groww's holdings plus today's fills not in
    them yet; `app_*` = what the tracker row holds. Averages are compared only with no fill in between."""
    if not linked:
        return (
            UNMATCHED,
            "Groww holds this, but it is not matched to an NSE stock yet, so it is not in the table",
        )
    app = app_qty or 0.0
    if not _same_qty(app, shown_qty):
        return CHECK, f"Tracker shows {_shares(app)}; Groww shows {_shares(shown_qty)} after today's trades"
    if not _same_qty(shown_qty, groww_qty):
        moved = shown_qty - groww_qty
        verb = "bought" if moved > 0 else "sold"
        note = f"{_shares(moved)} {verb} today; Groww's holdings list shows them after settlement"
        return FILLS, note
    if app > _QTY_EPS and not _same_avg(app_avg, groww_avg):
        return CHECK, f"Average buy differs: tracker ₹{app_avg:,.2f}, Groww ₹{groww_avg:,.2f}"
    return MATCH, "Same as Groww"


def reconcile(db: Session, *, user_id: int, today: date, pending: dict[int, float] | None = None) -> dict:
    """Every stock in the latest complete Groww snapshot, plus tracker rows Groww no longer lists, each with a
    status. `pending` = unexplained sold shares per item id (shown as a note, never guessed into a price)."""
    sync = db.scalar(
        select(GrowwSync).where(GrowwSync.status == SYNC_COMPLETE).order_by(GrowwSync.id.desc()).limit(1)
    )
    if sync is None:
        return {"synced_at": None, "rows": [], "counts": {}}
    holdings = list(db.scalars(select(GrowwHolding).where(GrowwHolding.sync_id == sync.id)))
    items = list(
        db.scalars(
            select(UserWatchlistItem).where(
                UserWatchlistItem.user_id == user_id,
                UserWatchlistItem.removed_at.is_(None),
                UserWatchlistItem.groww_isin.is_not(None),
            )
        )
    )
    by_isin = {i.groww_isin: i for i in items}
    ids = {h.instrument_id for h in holdings if h.instrument_id is not None}
    symbols = dict(
        db.execute(select(Instrument.id, Instrument.tradingsymbol).where(Instrument.id.in_(ids))).all()
    )
    pending = pending or {}
    rows: list[dict] = []
    seen: set[str] = set()
    for h in sorted(holdings, key=lambda x: (x.trading_symbol or "", x.id)):
        isin = (h.isin or "").strip()
        if not isin:
            continue
        seen.add(isin)
        item = by_isin.get(isin)
        linked = item is not None and h.match_state == MATCH_CONFIRMED
        qty = h.quantity or 0.0
        shown_qty, shown_avg, _ = groww_fills.shown_position(db, isin, qty, h.average_price, today)
        rows.append(
            _row(
                h.trading_symbol,
                symbols.get(h.instrument_id),
                isin,
                qty,
                h.average_price,
                shown_qty,
                shown_avg,
                item if linked else None,
                pending,
            )
        )
    for item in items:
        if item.groww_isin in seen or item.held_state == "not_held" or not (item.quantity or 0) > 0:
            continue
        # The tracker still holds it but Groww's latest list does not: fine only if today's buy explains it.
        shown_qty, shown_avg, _ = groww_fills.shown_position(db, item.groww_isin, 0.0, None, today)
        rows.append(_row(None, item.symbol, item.groww_isin, 0.0, None, shown_qty, shown_avg, item, pending))
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {
        "synced_at": sync.finished_at.isoformat() if sync.finished_at else None,
        "rows": rows,
        "counts": counts,
    }


def _row(groww_symbol, symbol, isin, qty, avg, shown_qty, shown_avg, item, pending) -> dict:
    status, note = compare(
        linked=item is not None,
        groww_qty=qty,
        groww_avg=avg,
        shown_qty=shown_qty,
        app_qty=item.quantity if item is not None else None,
        app_avg=item.buy_price if item is not None else None,
    )
    left = pending.get(item.id) if item is not None else None
    return {
        "isin": isin,
        "groww_symbol": groww_symbol,
        "symbol": item.symbol if item is not None else symbol,
        "groww_qty": qty,
        "groww_avg": avg,
        "shown_qty": shown_qty,
        "app_qty": item.quantity if item is not None else None,
        "app_avg": item.buy_price if item is not None else None,
        "pending_sale_qty": left or None,
        "status": status,
        "note": note,
    }
