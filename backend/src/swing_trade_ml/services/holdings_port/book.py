"""The holdings read model: one row per (source, security_id), and consolidation across sources.

This is the in-memory shape of the future table (`holding_sources`-style, source column included). It has no
database yet: the design note says what the table would look like.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Holding:
    security_id: int
    source: str
    account_id: str
    quantity: Decimal
    average_price: Decimal | None
    as_of: datetime


@dataclass(frozen=True)
class ConsolidatedHolding:
    """One security across every account. `sources` says who reported it (never double counted)."""

    security_id: int
    quantity: Decimal
    average_price: Decimal | None
    sources: tuple[str, ...]


@dataclass
class HoldingsBook:
    _rows: dict[tuple[str, int], Holding] = field(default_factory=dict)

    def get(self, source: str, security_id: int) -> Holding | None:
        return self._rows.get((source, security_id))

    def rows(self, source: str | None = None) -> list[Holding]:
        found = [h for (s, _), h in self._rows.items() if source is None or s == source]
        return sorted(found, key=lambda h: (h.source, h.security_id))

    def upsert(self, holding: Holding) -> None:
        self._rows[(holding.source, holding.security_id)] = holding

    def remove(self, source: str, security_id: int) -> None:
        self._rows.pop((source, security_id), None)


def consolidate(book: HoldingsBook) -> list[ConsolidatedHolding]:
    """Union of all sources by `security_id`, without double counting.

    Rules: within one real account (`account_id`) only the freshest source counts for a security, so two
    providers reading the same demat account do not add up. Different accounts do add up.
    """
    freshest: dict[tuple[str, int], Holding] = {}
    for h in book.rows():
        key = (h.account_id, h.security_id)
        cur = freshest.get(key)
        if cur is None or (h.as_of, h.source) > (cur.as_of, cur.source):
            freshest[key] = h
    by_security: dict[int, list[Holding]] = {}
    for h in freshest.values():
        by_security.setdefault(h.security_id, []).append(h)
    out = []
    for sid in sorted(by_security):
        parts = by_security[sid]
        qty = sum((p.quantity for p in parts), Decimal(0))
        priced = [p for p in parts if p.average_price is not None and p.quantity > 0]
        cost_qty = sum((p.quantity for p in priced), Decimal(0))
        avg = sum((p.quantity * p.average_price for p in priced), Decimal(0)) / cost_qty if cost_qty else None
        out.append(ConsolidatedHolding(sid, qty, avg, tuple(sorted({p.source for p in parts}))))
    return out
