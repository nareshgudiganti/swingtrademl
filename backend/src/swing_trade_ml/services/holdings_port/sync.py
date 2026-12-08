"""Idempotent sync of one provider into the holdings book, keyed by `security_id`.

Rules (all lean toward caution):
* A row whose stock the identity resolver does not recognise is reported in `unresolved` and never stored.
* Two rows of one snapshot that resolve to the same security are merged (quantities add, average price is
  weighted), so a source never holds one security twice.
* Syncing the same snapshot again changes nothing.
* A holding that vanished from the provider is removed ONLY after a COMPLETE snapshot. PARTIAL, EMPTY or a
  failed read never remove anything (an outage must not look like "everything was sold").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services.holdings_port.base import (
    COMPLETE,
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
    status: str  # complete | partial | empty | failed
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    unresolved: tuple[ProviderRow, ...] = field(default_factory=tuple)


def _merge(rows: list[tuple[int, ProviderRow]]) -> dict[int, tuple[Decimal, Decimal | None]]:
    merged: dict[int, tuple[Decimal, Decimal | None]] = {}
    for sid, row in rows:
        qty, avg = merged.get(sid, (Decimal(0), None))
        new_qty = qty + row.quantity
        if row.average_price is None:
            new_avg = avg
        elif avg is None or new_qty == 0:
            new_avg = row.average_price
        else:
            new_avg = (qty * avg + row.quantity * row.average_price) / new_qty
        merged[sid] = (new_qty, new_avg)
    return merged


def sync_holdings(db: Any, provider: HoldingsProvider, book: HoldingsBook) -> SyncResult:
    try:
        snap = provider.fetch_holdings()
    except HoldingsProviderError:
        return SyncResult(source=provider.name, status="failed")
    if snap.status not in SNAPSHOT_STATUSES:
        return SyncResult(source=snap.source, status="failed")

    on_date = snap.as_of.astimezone(IST).date()  # a symbol means the stock it named on the snapshot's day
    resolved: list[tuple[int, ProviderRow]] = []
    unresolved: list[ProviderRow] = []
    for row in snap.rows:
        if row.quantity < 0:
            unresolved.append(row)
            continue
        sid = resolve(
            db, symbol=row.symbol, isin=row.isin, token=row.token, exchange=row.exchange, on_date=on_date
        )
        (resolved.append((sid, row)) if sid is not None else unresolved.append(row))

    added = updated = unchanged = 0
    merged = _merge(resolved)
    for sid, (qty, avg) in merged.items():
        new = Holding(sid, snap.source, snap.account_id, qty, avg, snap.as_of)
        cur = book.get(snap.source, sid)
        if cur is None:
            added += 1
        elif (cur.quantity, cur.average_price, cur.account_id) == (qty, avg, snap.account_id):
            unchanged += 1
            continue  # same data: keep the stored row (and its as_of) exactly as it was
        else:
            updated += 1
        book.upsert(new)

    removed = 0
    if snap.status == COMPLETE and not unresolved:
        for held in book.rows(snap.source):
            if held.security_id not in merged:
                book.remove(snap.source, held.security_id)
                removed += 1
    return SyncResult(snap.source, snap.status, added, updated, removed, unchanged, tuple(unresolved))
