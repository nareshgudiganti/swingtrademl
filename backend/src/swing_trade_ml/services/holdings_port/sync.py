"""Idempotent sync of one provider into the holdings book, keyed by (source, account, security_id).

Rules (all lean toward caution):
* A row whose stock the identity resolver does not recognise is reported in `unresolved` and never stored.
  A row with a negative quantity is reported in `rejected`. Either one makes the read PARTIAL.
* Rows of one snapshot that resolve to the same security are merged (quantities add; the average price is
  cost over PRICED quantity, so the order of rows never matters). A merged quantity of 0 is not stored.
* Syncing the same snapshot again changes nothing except `last_seen`.
* A holding that vanished from the provider is removed ONLY after a COMPLETE snapshot that has rows, and only
  from the same source AND account. A snapshot with no rows is EMPTY whatever it says: it never removes
  anything (clearing a sold-out account needs an explicit, owner-approved path, which is not built).
* A read older than the newest one recorded for that source and account is `stale`: nothing is written.
* A COMPLETE read whose rows all come to quantity 0 is treated as EMPTY and removes nothing.
* `as_of` must be timezone-aware.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services.holdings_port.base import (
    COMPLETE,
    EMPTY,
    PARTIAL,
    SNAPSHOT_STATUSES,
    HoldingsProvider,
    HoldingsProviderError,
    ProviderRow,
)
from swing_trade_ml.services.holdings_port.book import Holding, HoldingsBook
from swing_trade_ml.services.identity import resolve


@dataclass(frozen=True)
class SyncResult:
    source: str
    status: str  # complete | partial | empty | failed | stale (the status the read was TREATED as)
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    unresolved: tuple[ProviderRow, ...] = field(default_factory=tuple)
    rejected: tuple[ProviderRow, ...] = field(default_factory=tuple)


def _merge(rows: list[tuple[int, ProviderRow]]) -> dict[int, tuple[Decimal, Decimal | None]]:
    """security_id -> (total quantity, average price). The price is over priced quantity only; order-free."""
    qty: dict[int, Decimal] = {}
    priced_qty: dict[int, Decimal] = {}
    priced_cost: dict[int, Decimal] = {}
    for sid, row in rows:
        qty[sid] = qty.get(sid, Decimal(0)) + row.quantity
        if row.average_price is not None and row.quantity > 0:
            priced_qty[sid] = priced_qty.get(sid, Decimal(0)) + row.quantity
            priced_cost[sid] = priced_cost.get(sid, Decimal(0)) + row.quantity * row.average_price
    return {
        sid: (q, priced_cost[sid] / priced_qty[sid] if priced_qty.get(sid) else None)
        for sid, q in qty.items()
    }


def sync_holdings(db: Any, provider: HoldingsProvider, book: HoldingsBook) -> SyncResult:
    try:
        snap = provider.fetch_holdings()
    except HoldingsProviderError:
        return SyncResult(source=provider.name, status="failed")
    if snap.status not in SNAPSHOT_STATUSES:
        return SyncResult(source=snap.source, status="failed")
    if snap.as_of.tzinfo is None:
        raise ValueError("snapshot as_of must be timezone-aware")
    seen = book.read_info(snap.source, snap.account_id)
    if seen is not None and snap.as_of < seen.last_seen:
        return SyncResult(source=snap.source, status="stale")  # an older read never overwrites a newer one

    on_date = snap.as_of.astimezone(IST).date()  # a symbol means the stock it named on the snapshot's day
    resolved: list[tuple[int, ProviderRow]] = []
    unresolved: list[ProviderRow] = []
    rejected: list[ProviderRow] = []
    for row in snap.rows:
        if row.quantity < 0:
            rejected.append(row)
            continue
        sid = resolve(
            db, symbol=row.symbol, isin=row.isin, token=row.token, exchange=row.exchange, on_date=on_date
        )
        (resolved.append((sid, row)) if sid is not None else unresolved.append(row))

    # What the read may be trusted for. No rows is EMPTY whatever it claims; an unusable row means PARTIAL.
    status = snap.status
    if not snap.rows:
        status = EMPTY
    elif status == COMPLETE and (unresolved or rejected):
        status = PARTIAL

    added = updated = unchanged = 0
    merged = {sid: v for sid, v in _merge(resolved).items() if v[0] > 0}
    if not merged:
        status = EMPTY  # nothing held after merging (all zero): never clears an account
    for sid, (qty, avg) in merged.items():
        cur = book.get(snap.source, snap.account_id, sid)
        if cur is None:
            added += 1
            book.upsert(Holding(sid, snap.source, snap.account_id, qty, avg, snap.as_of, snap.as_of))
        elif (cur.quantity, cur.average_price) == (qty, avg):
            unchanged += 1
            book.upsert(replace(cur, last_seen=max(cur.last_seen, snap.as_of)))  # seen again, not "updated"
        else:
            updated += 1
            book.upsert(Holding(sid, snap.source, snap.account_id, qty, avg, snap.as_of, snap.as_of))

    removed = 0
    if status == COMPLETE:
        for held in book.rows(source=snap.source, account_id=snap.account_id):
            if held.security_id not in merged:
                book.remove(snap.source, snap.account_id, held.security_id)
                removed += 1
    book.record_read(snap.source, snap.account_id, status, snap.as_of)
    return SyncResult(
        snap.source, status, added, updated, removed, unchanged, tuple(unresolved), tuple(rejected)
    )
