"""The stock behind each personal watchlist row (#476). Reads through the identity layer; no second resolver.

A row stores `security_id` when it is added (the add path asks `identity.writer.ensure_for_instrument`,
as score history and the ledger do). Rows written before that keep NULL until the backfill below links
them; until then they are read as their symbol was on the day they were added
(`identity.consumers.security_for_symbol`), so a symbol change does not lose the company.

Display only: nothing in trading, sizing, exits, limits or the Brain reads the personal list.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services.identity.consumers import security_for_symbol
from swing_trade_ml.services.identity.intelligence_reads import instrument_ids_for

log = structlog.get_logger(__name__)

EXCHANGE = "NSE"


def security_for_row(db: Session, row: UserWatchlistItem) -> int | None:
    """The row's stock: its stored ID, else its symbol as it was on the day it was added (None if unknown)."""
    if row.security_id is not None:
        return row.security_id
    return security_for_symbol(db, row.symbol, on=row.added_at, exchange=EXCHANGE)


def _names_by_security(db: Session, security_ids: set[int]) -> dict[int, str | None]:
    """Company name per stock, through the identity layer's instrument lookup (the stored link, else the
    symbol the stock carries); the active listing first. A fixed number of statements."""
    by_sid = instrument_ids_for(db, security_ids)
    all_ids = {iid for ids in by_sid.values() for iid in ids}
    if not all_ids:
        return {}
    listings = {
        iid: (name, active)
        for iid, name, active in db.execute(
            select(Instrument.id, Instrument.name, Instrument.is_active).where(
                Instrument.id.in_(all_ids), Instrument.exchange == EXCHANGE
            )
        )
    }
    out: dict[int, str | None] = {}
    for sid, ids in by_sid.items():
        found = sorted((listings[i] for i in set(ids) if i in listings), key=lambda x: not x[1])
        if found:
            out[sid] = found[0][0]
    return out


def _names_by_symbol(db: Session, symbols: Iterable[str]) -> dict[str, str | None]:
    symbols = sorted(set(symbols))
    if not symbols:
        return {}
    rows = db.execute(
        select(Instrument.tradingsymbol, Instrument.name).where(
            Instrument.exchange == EXCHANGE, Instrument.tradingsymbol.in_(symbols)
        )
    ).all()
    return dict(rows)


def names_for(db: Session, rows: list[UserWatchlistItem]) -> dict[int, str | None]:
    """Company name per row id. Rows with an ID: by the stock (one query). Rows without: by their symbol
    (one query); only a row whose symbol no longer names a stock is resolved through its rename (rare)."""
    by_sid = _names_by_security(db, {r.security_id for r in rows if r.security_id is not None})
    legacy = [r for r in rows if r.security_id is None]
    by_symbol = _names_by_symbol(db, (r.symbol for r in legacy))
    out: dict[int, str | None] = {}
    renamed: dict[int, int] = {}
    for r in rows:
        if r.security_id is not None:
            out[r.id] = by_sid.get(r.security_id)
        elif by_symbol.get(r.symbol) is not None:
            out[r.id] = by_symbol[r.symbol]
        else:
            sid = security_for_row(db, r)
            out[r.id] = None
            if sid is not None:
                renamed[r.id] = sid
    if renamed:
        found = _names_by_security(db, set(renamed.values()))
        for row_id, sid in renamed.items():
            out[row_id] = found.get(sid)
    return out


def renames_for(db: Session, rows: list[UserWatchlistItem]) -> dict[int, dict]:
    """Row id -> {old_symbol, new_symbol, changed_on} for a stock whose symbol changed after the row was
    saved.

    Read from the identity layer's symbol history by the row's stock id (never by guessing a name): the
    note exists only when the row's symbol is one this very stock used to carry and it now carries
    another. A stock that never changed its symbol, or whose history does not hold the row's symbol,
    gets no entry. One statement for the list; display only."""
    from swing_trade_ml.db.models.identity import SecuritySymbol

    sids = {r.id: sid for r in rows if (sid := security_for_row(db, r)) is not None}
    if not sids:
        return {}
    history: dict[int, list[tuple[str, date, date | None]]] = {}
    for sid, symbol, valid_from, valid_to in db.execute(
        select(
            SecuritySymbol.security_id,
            SecuritySymbol.symbol,
            SecuritySymbol.valid_from,
            SecuritySymbol.valid_to,
        ).where(SecuritySymbol.security_id.in_(set(sids.values())), SecuritySymbol.exchange == EXCHANGE)
    ):
        history.setdefault(sid, []).append((symbol, valid_from, valid_to))
    out: dict[int, dict] = {}
    for row in rows:
        entries = history.get(sids.get(row.id, -1), [])
        current = max((e for e in entries if e[2] is None), key=lambda e: e[1], default=None)
        if current is None or current[0].upper() == row.symbol.upper():
            continue
        if row.symbol.upper() not in {e[0].upper() for e in entries}:
            continue  # the row's symbol was never this stock's: say nothing rather than guess
        out[row.id] = {"old_symbol": row.symbol, "new_symbol": current[0], "changed_on": current[1]}
    return out


def active_row_for_security(
    db: Session, user_id: int, security_id: int, *, other_than: str
) -> UserWatchlistItem | None:
    """The person's active row for this stock under another symbol (an old one, before a rename), if any."""
    rows = db.scalars(
        select(UserWatchlistItem).where(
            UserWatchlistItem.user_id == user_id,
            UserWatchlistItem.removed_at.is_(None),
            UserWatchlistItem.symbol != other_than,
        )
    )
    for row in rows:
        if security_for_row(db, row) == security_id:
            return row
    return None


def backfill_watchlist_security_ids(db: Session) -> dict[str, int]:
    """Fill the empty `security_id` of personal list rows through the identity layer. Idempotent: a row
    that has a value is never touched, a row that cannot be resolved stays NULL, and no security is
    created. Groww-linked rows are also covered by Groww's own backfill. Does not commit."""
    counts = {"resolved": 0, "unresolved": 0}
    rows = list(db.scalars(select(UserWatchlistItem).where(UserWatchlistItem.security_id.is_(None))))
    for row in rows:
        sid = security_for_symbol(db, row.symbol, on=row.added_at, exchange=EXCHANGE)
        if sid is None:
            counts["unresolved"] += 1
            continue
        row.security_id = sid
        counts["resolved"] += 1
    db.flush()
    log.info("watchlist_identity.backfill", **counts)
    return counts
