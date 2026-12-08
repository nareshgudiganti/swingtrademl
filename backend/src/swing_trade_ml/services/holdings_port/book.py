"""The holdings read model: one row per (source, account, security), and consolidation across sources.

This is the in-memory shape of the future table (source column included). It has no database yet: the design
note says what the table would look like.

Two timestamps per row, both from the provider's snapshot (never the wall clock, so replays are exact):
* `as_of`: when this quantity and price last CHANGED.
* `last_seen`: when a successful read last saw the row. Freshness is decided on `last_seen`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from swing_trade_ml.services.holdings_port.base import COMPLETE


@dataclass(frozen=True)
class Holding:
    security_id: int
    source: str
    account_id: str
    quantity: Decimal
    average_price: Decimal | None
    as_of: datetime
    last_seen: datetime


@dataclass(frozen=True)
class ReadInfo:
    """What the book knows about the reads of one (source, account)."""

    last_seen: datetime
    last_complete: datetime | None  # the latest COMPLETE read, if there ever was one


@dataclass(frozen=True)
class ConsolidatedHolding:
    """One security across every account. `sources` says who reported it (never double counted)."""

    security_id: int
    quantity: Decimal
    average_price: Decimal | None
    sources: tuple[str, ...]


@dataclass
class HoldingsBook:
    _rows: dict[tuple[str, str, int], Holding] = field(default_factory=dict)
    _reads: dict[tuple[str, str], ReadInfo] = field(default_factory=dict)

    def get(self, source: str, account_id: str, security_id: int) -> Holding | None:
        return self._rows.get((source, account_id, security_id))

    def rows(self, source: str | None = None, account_id: str | None = None) -> list[Holding]:
        found = [
            h
            for h in self._rows.values()
            if (source is None or h.source == source) and (account_id is None or h.account_id == account_id)
        ]
        return sorted(found, key=lambda h: (h.source, h.account_id, h.security_id))

    def upsert(self, holding: Holding) -> None:
        self._rows[(holding.source, holding.account_id, holding.security_id)] = holding

    def remove(self, source: str, account_id: str, security_id: int) -> None:
        self._rows.pop((source, account_id, security_id), None)

    def record_read(self, source: str, account_id: str, status: str, seen_at: datetime) -> None:
        """Remember a successful read. Only a COMPLETE one can make this source the account's authority."""
        cur = self._reads.get((source, account_id))
        last_seen = max(seen_at, cur.last_seen) if cur else seen_at
        complete = cur.last_complete if cur else None
        if status == COMPLETE:
            complete = max(seen_at, complete) if complete else seen_at
        self._reads[(source, account_id)] = ReadInfo(last_seen, complete)

    def read_info(self, source: str, account_id: str) -> ReadInfo | None:
        return self._reads.get((source, account_id))

    def accounts(self) -> list[str]:
        return sorted({h.account_id for h in self._rows.values()} | {a for _, a in self._reads})


def _account_view(book: HoldingsBook, account_id: str) -> list[Holding]:
    """The holdings of ONE real account, taken from exactly one source per stock, never added together.

    The whole list comes from the source with the latest COMPLETE read, so a stock sold there does not return
    from an older source. Only while no source has a COMPLETE read do the sources fill in for each other, and
    then the most recently seen row for each stock wins.
    """
    complete = [
        (info.last_complete, src)
        for (src, acct), info in book._reads.items()
        if acct == account_id and info.last_complete is not None
    ]
    if complete:
        authority = max(complete)[1]
        return book.rows(source=authority, account_id=account_id)
    best: dict[int, Holding] = {}
    for h in book.rows(account_id=account_id):
        cur = best.get(h.security_id)
        if cur is None or (h.last_seen, h.source) > (cur.last_seen, cur.source):
            best[h.security_id] = h
    return list(best.values())


def consolidate(book: HoldingsBook) -> list[ConsolidatedHolding]:
    """Union of all accounts by `security_id`. Different accounts add up; one account is never doubled."""
    by_security: dict[int, list[Holding]] = {}
    for account_id in book.accounts():
        for h in _account_view(book, account_id):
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
