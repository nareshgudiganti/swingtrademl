"""Which security is this Groww stock? (#715 G1)

Groww rows (holdings, fills, Groww Tracker rows) carry an ISIN, a Groww symbol and, once the owner or an exact
symbol match has confirmed it, an `instruments.id`. This module turns those into the one `security_id`
using the identity package only (`resolve`, `security_for_instrument`). It never creates a security,
never adds an alias on its own and never guesses:

* An identifier is looked up on its own; every one that answers must name the SAME security. Two that name
  different securities are a conflict and the answer is None (unresolved), not one of them.
* A malformed ISIN is unresolved. An unknown stock is unresolved. Unresolved rows still sync and still show.
* `resolve` never writes, so these functions are safe on a read path.

`backfill_security_ids` fills the empty `security_id` of existing rows (idempotent, never overwrites a value,
never changes quantities, prices, dates, sale links or history).
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.groww import MATCH_CONFIRMED, GrowwFill, GrowwHolding, StockAlias
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services.identity import PROVIDER_GROWW, normalize_isin, resolve
from swing_trade_ml.services.identity.consumers import security_for_instrument
from swing_trade_ml.services.identity.db import DbStore

logger = logging.getLogger(__name__)

PROVIDER = "groww"
REASON_NOT_RECOGNISED = "not_recognised"
REASON_CONFLICT = "conflict"


def confirmed_instrument_id(db: Session, isin: str) -> int | None:
    """The stock the owner (or an exact match) saved for this Groww ISIN. `stock_aliases` stays as it was."""
    return db.scalar(
        select(StockAlias.instrument_id).where(
            StockAlias.provider == PROVIDER, StockAlias.external_id == isin
        )
    )


def explain(
    db: Session,
    *,
    isin: str | None,
    symbol: str | None = None,
    instrument_id: int | None = None,
    on_date: date | None = None,
) -> tuple[int | None, str | None]:
    """(security_id, None) when the identifiers agree on one security, else (None, reason).

    `symbol` is an NSE trading symbol (a tracker row's); `instrument_id` is the confirmed stock of a holding.
    When the ISIN is present but no instrument is given, the saved Groww match for that ISIN is used."""
    clean = normalize_isin(isin) if isin else None
    if isin and clean is None:
        return None, REASON_NOT_RECOGNISED  # a malformed ISIN is never guessed around
    found: set[int] = set()
    if clean is not None:
        by_isin = resolve(db, isin=clean)
        if by_isin is not None:
            found.add(by_isin)
        by_alias = DbStore(db).id_by_alias(PROVIDER_GROWW, clean)  # the owner-confirmed Groww mapping
        if by_alias is not None:
            found.add(by_alias)
        if instrument_id is None:
            instrument_id = confirmed_instrument_id(db, clean)
    if instrument_id is not None:
        by_instrument = security_for_instrument(db, instrument_id)
        if by_instrument is not None:
            found.add(by_instrument)
    if symbol:
        by_symbol = resolve(db, symbol=symbol, on_date=on_date)
        if by_symbol is not None:
            found.add(by_symbol)
    if len(found) == 1:
        return next(iter(found)), None
    return None, REASON_CONFLICT if found else REASON_NOT_RECOGNISED


def security_for_groww(db: Session, **kwargs: Any) -> int | None:
    return explain(db, **kwargs)[0]


def _fill_column(
    db: Session, model: Any, rows: list[Any], find: Any, counts: dict[str, int], key: str
) -> None:
    cache: dict[Any, tuple[int | None, str | None]] = {}
    for row in rows:
        ident = find(row)
        if ident not in cache:
            cache[ident] = explain(db, **dict(ident))
        sid, reason = cache[ident]
        if sid is None:
            counts[f"{key}_unresolved"] += 1
            counts[f"{key}_conflict"] += reason == REASON_CONFLICT
            continue
        db.execute(
            update(model).where(model.id == row.id, model.security_id.is_(None)).values(security_id=sid)
        )
        counts[f"{key}_resolved"] += 1


def backfill_security_ids(db: Session, *, today: date | None = None) -> dict[str, int]:
    """Fill the empty `security_id` of Groww holdings, fills and Groww-linked tracker rows. Idempotent: a row
    that has a value is never touched, and a row that cannot be resolved stays NULL. Does not commit."""
    counts = {
        f"{k}_{s}": 0 for k in ("holdings", "fills", "items") for s in ("resolved", "unresolved", "conflict")
    }
    holdings = list(db.scalars(select(GrowwHolding).where(GrowwHolding.security_id.is_(None))))
    _fill_column(
        db,
        GrowwHolding,
        holdings,
        # A suggested (unconfirmed) match never counts: wrong is worse than NULL (#715 review).
        lambda r: (
            ("isin", r.isin or None),
            ("instrument_id", r.instrument_id if r.match_state == MATCH_CONFIRMED else None),
        ),
        counts,
        "holdings",
    )
    fills = list(db.scalars(select(GrowwFill).where(GrowwFill.security_id.is_(None))))
    _fill_column(db, GrowwFill, fills, lambda r: (("isin", r.isin or None),), counts, "fills")
    items = list(
        db.scalars(
            select(UserWatchlistItem).where(
                UserWatchlistItem.security_id.is_(None),
                (UserWatchlistItem.source == "groww") | (UserWatchlistItem.groww_isin.is_not(None)),
            )
        )
    )
    _fill_column(
        db,
        UserWatchlistItem,
        items,
        lambda r: (("isin", r.groww_isin), ("symbol", r.symbol), ("on_date", today)),
        counts,
        "items",
    )
    logger.info("groww security_id backfill: %s", counts)
    return counts
