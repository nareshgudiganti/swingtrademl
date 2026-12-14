"""The only code that creates or changes securities, symbol history and aliases (#389 S1).

Rules (IDENTITY-CONTRACTS.md section 1): a security is never deleted and its id never reused; a rename closes
the old symbol row and opens a new one; a re-issued Kite token is added as another alias of the SAME security;
an ISIN belongs to one security and a conflict is reported, never settled by guessing. Every function is
idempotent: calling it twice changes nothing the second time. None of them commits; the caller does.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.identity import SECURITY_ACTIVE, Security, SecurityAlias, SecuritySymbol
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.services.identity import (
    PROVIDER_ISIN,
    PROVIDER_KITE_TOKEN,
    normalize_isin,
    normalize_symbol,
    resolve,
    same_company,
)

EARLIEST = date(2000, 1, 1)


class IdentityConflictError(Exception):
    """An id already belongs to a different security. Listed for the owner, never merged automatically."""


def create_security(db: Session, *, isin: str | None = None, name: str | None = None) -> int:
    clean = None
    if isin is not None:
        clean = normalize_isin(isin)
        if clean is None:
            raise ValueError("not a valid ISIN")
        existing = db.scalar(select(Security.id).where(Security.isin == clean))
        if existing is not None:
            return existing
    row = Security(isin=clean, name=name, status=SECURITY_ACTIVE)
    db.add(row)
    db.flush()
    return row.id


def attach_isin(db: Session, security_id: int, isin: str) -> None:
    """Give a security its ISIN (once). Another security already holding it is a conflict for the owner."""
    clean = normalize_isin(isin)
    if clean is None:
        raise ValueError("not a valid ISIN")
    row = db.get(Security, security_id)
    if row is None:
        raise ValueError("no such security")
    if row.isin == clean:
        return
    holder = db.scalar(select(Security.id).where(Security.isin == clean))
    if holder is not None and holder != security_id:
        raise IdentityConflictError(f"ISIN {clean} already belongs to security {holder}")
    if row.isin is not None:
        raise IdentityConflictError(f"security {security_id} already has the ISIN {row.isin}")
    row.isin = clean
    add_alias(db, security_id, PROVIDER_ISIN, clean)
    db.flush()


def add_alias(db: Session, security_id: int, provider: str, external_id: str) -> None:
    existing = db.scalar(
        select(SecurityAlias.security_id).where(
            SecurityAlias.provider == provider, SecurityAlias.external_id == external_id
        )
    )
    if existing is None:
        # Two requests can reach this point for the same stock at once (the select above sees neither's row).
        # ON CONFLICT DO NOTHING makes the second one wait for the first to commit and then do nothing; the
        # re-read below then says whose alias it is (#337 load test: this was a UniqueViolation, an HTTP 500).
        db.execute(
            pg_insert(SecurityAlias)
            .values(security_id=security_id, provider=provider, external_id=external_id)
            .on_conflict_do_nothing(constraint="uq_security_aliases_provider_external")
        )
        db.flush()
        existing = db.scalar(
            select(SecurityAlias.security_id).where(
                SecurityAlias.provider == provider, SecurityAlias.external_id == external_id
            )
        )
    if existing != security_id:
        raise IdentityConflictError(f"{provider} id {external_id} already belongs to security {existing}")


def set_symbol(
    db: Session, security_id: int, symbol: str, valid_from: date, *, exchange: str = "NSE"
) -> None:
    """Make `symbol` the security's symbol from `valid_from`; a different open symbol ends the day before."""
    clean = normalize_symbol(symbol)
    if clean is None:
        raise ValueError("not a valid symbol")
    open_rows = list(
        db.scalars(
            select(SecuritySymbol).where(
                SecuritySymbol.security_id == security_id,
                SecuritySymbol.exchange == exchange,
                SecuritySymbol.valid_to.is_(None),
            )
        )
    )
    if any(r.symbol == clean for r in open_rows):
        return
    for row in open_rows:
        row.valid_to = max(row.valid_from, valid_from - timedelta(days=1))
    taken = db.scalar(
        select(SecuritySymbol.security_id).where(
            SecuritySymbol.exchange == exchange,
            SecuritySymbol.symbol == clean,
            SecuritySymbol.valid_to.is_(None),
        )
    )
    if taken is not None and taken != security_id:
        raise IdentityConflictError(f"{exchange}:{clean} is the current symbol of security {taken}")
    # Same race as the alias: a concurrent writer of the same symbol row makes this one wait, then do nothing.
    db.execute(
        pg_insert(SecuritySymbol)
        .values(security_id=security_id, exchange=exchange, symbol=clean, valid_from=valid_from)
        .on_conflict_do_nothing(constraint="uq_security_symbols_exchange_symbol_from")
    )
    db.flush()
    # The unique key has no security id, so "nothing inserted" means that row exists: harmless when it is this
    # security's own (a concurrent writer of the same fact), a conflict when it belongs to another security
    # (the rows closed above are then undone by the caller's rollback).
    holder = db.scalar(
        select(SecuritySymbol.security_id).where(
            SecuritySymbol.exchange == exchange,
            SecuritySymbol.symbol == clean,
            SecuritySymbol.valid_from == valid_from,
        )
    )
    if holder != security_id:
        raise IdentityConflictError(
            f"{exchange}:{clean} from {valid_from} already belongs to security {holder}"
        )


def mark_delisted(db: Session, security_id: int, on_date: date, *, exchange: str = "NSE") -> None:
    """The security stays, with its history; its open symbol ends on `on_date`. Its id is never reused."""
    row = db.get(Security, security_id)
    if row is None:
        raise ValueError("no such security")
    row.status = "delisted"
    for sym in db.scalars(
        select(SecuritySymbol).where(
            SecuritySymbol.security_id == security_id,
            SecuritySymbol.exchange == exchange,
            SecuritySymbol.valid_to.is_(None),
        )
    ):
        sym.valid_to = max(sym.valid_from, on_date)
    db.flush()


def ensure_for_instrument(db: Session, instrument: Instrument) -> int:
    """The security for one `instruments` row, creating it (without an ISIN yet) when there is none.

    Order: the token alias; else the symbol's history (a RE-ISSUED token: the new token becomes another alias
    of the same security); else a new security. Idempotent.

    A leftover row is never re-linked into today's symbol (#982): when the row's symbol is one this security
    has already closed and another of its own instruments rows carries its open symbol (the row `link_rename`
    leaves behind), the security is returned and nothing is written. A rename back on the one token still
    follows; a rename back that leaves two rows disagreeing is the owner's `admin link-rename` step.
    """
    token = str(instrument.instrument_token)
    found = resolve(db, token=token)
    if found is not None:
        if _is_leftover_row(db, found, instrument):
            return found
        start = _start(db, found, instrument)
        set_symbol(db, found, instrument.tradingsymbol, start, exchange=instrument.exchange)
        return found
    found = resolve(db, symbol=instrument.tradingsymbol, exchange=instrument.exchange)
    if found is not None:
        holder = db.get(Security, found)
        if holder is not None and not same_company(
            name_a=holder.name, name_b=instrument.name, isin_a=holder.isin
        ):
            # This symbol's history is another company's, as far as the names show: not linked by guessing.
            raise IdentityConflictError(
                f"{instrument.exchange}:{instrument.tradingsymbol} belongs to security {found}, "
                "and this instrument's name does not match: left for review"
            )
    if found is None:
        try:
            # In a savepoint: when another request wins the race for this token, the security made here is
            # undone with it (no orphan), and the winner's security is used.
            with db.begin_nested():
                created = create_security(db, name=instrument.name)
                add_alias(db, created, PROVIDER_KITE_TOKEN, token)
            found = created
        except IdentityConflictError:
            found = resolve(db, token=token)
            if found is None:
                raise
    else:
        add_alias(db, found, PROVIDER_KITE_TOKEN, token)
    start = _start(db, found, instrument)
    set_symbol(db, found, instrument.tradingsymbol, start, exchange=instrument.exchange)
    return found


def link_rename(
    db: Session, security_id: int, new_instrument: Instrument, effective_from: date
) -> dict[str, int]:
    """An owner step (R02-T04, #960): a rename that came with a NEW Kite token joins the EXISTING security.

    The new token becomes another alias of `security_id`, the new symbol starts on `effective_from` (the old
    one ends the day before), and the unlinked instruments rows of its tokens, old and new, get its id.

    When the nightly already gave the new token a second security, that one is emptied only if nothing else
    points at it (no score or horizon history, no watchlist, fill, scan or simulation row, no ISIN, no other
    alias): its token alias moves here, its guessed symbol rows go, and the empty security stays (an id is
    never reused). Anything else raises IdentityConflictError. Nothing is merged silently, and a refusal at
    any step leaves nothing written. Idempotent. Never scheduled; run by `admin link-rename`. Does not commit.
    """
    if db.get(Security, security_id) is None:
        raise ValueError("no such security")
    token = str(new_instrument.instrument_token)
    exchange = new_instrument.exchange
    counts = {"alias_added": 0, "alias_moved": 0, "instruments_linked": 0}
    with db.begin_nested():
        holder = resolve(db, token=token)
        if holder is None:
            add_alias(db, security_id, PROVIDER_KITE_TOKEN, token)
            counts["alias_added"] = 1
        elif holder != security_id:
            _release_stray(db, holder, token)
            alias = db.scalar(
                select(SecurityAlias).where(
                    SecurityAlias.provider == PROVIDER_KITE_TOKEN, SecurityAlias.external_id == token
                )
            )
            alias.security_id = security_id
            db.flush()
            counts["alias_moved"] = 1
        set_symbol(db, security_id, new_instrument.tradingsymbol, effective_from, exchange=exchange)
        tokens = [
            int(t)
            for t in db.scalars(
                select(SecurityAlias.external_id).where(
                    SecurityAlias.security_id == security_id, SecurityAlias.provider == PROVIDER_KITE_TOKEN
                )
            )
        ]
        for row in db.scalars(
            select(Instrument).where(
                Instrument.exchange == exchange,
                Instrument.instrument_token.in_(tokens),
                Instrument.security_id.is_(None),
            )
        ):
            row.security_id = security_id
            counts["instruments_linked"] += 1
        db.flush()
    return counts


# The rows of a security the nightly made from an instrument alone, which link_rename may empty.
_STRAY_OWN_TABLES = {"security_aliases", "security_symbols", "instruments"}


def _release_stray(db: Session, stray_id: int, token: str) -> None:
    """Empty a second security that holds only `token`, or raise IdentityConflictError (nothing changed)."""
    stray = db.get(Security, stray_id)
    if stray.isin is not None:
        raise IdentityConflictError(f"security {stray_id} has the ISIN {stray.isin}: left for review")
    other_alias = db.scalar(
        select(SecurityAlias.id).where(
            SecurityAlias.security_id == stray_id,
            ~((SecurityAlias.provider == PROVIDER_KITE_TOKEN) & (SecurityAlias.external_id == token)),
        )
    )
    if other_alias is not None:
        raise IdentityConflictError(
            f"security {stray_id} has other ids besides token {token}: left for review"
        )
    used_by: set[str] = set()
    securities = Security.__table__
    for table in Security.metadata.sorted_tables:
        if table.name in _STRAY_OWN_TABLES:
            continue
        for fk in table.foreign_keys:
            if fk.column.table is not securities:
                continue
            if db.scalar(select(fk.parent).where(fk.parent == stray_id).limit(1)) is not None:
                used_by.add(table.name)
    if used_by:
        scored = {"score_ledger", "horizon_records"} & used_by
        what = "score or horizon history" if scored else "rows that point at it"
        raise IdentityConflictError(
            f"token {token} belongs to security {stray_id}, which already has {what} "
            f"({', '.join(sorted(used_by))}): never merged, left for review"
        )
    for row in db.scalars(select(SecuritySymbol).where(SecuritySymbol.security_id == stray_id)):
        db.delete(row)
    for row in db.scalars(select(Instrument).where(Instrument.security_id == stray_id)):
        row.security_id = None  # relinked to the real security by the caller
    db.flush()


def _is_leftover_row(db: Session, security_id: int, instrument: Instrument) -> bool:
    """True when `instrument` still carries a symbol this security has closed, while ANOTHER instruments row
    of the security's own Kite tokens carries a symbol that is open now: the old row a rename with a new
    token leaves in v1 (#982). Reads only; v1 rows are never changed."""
    exchange = instrument.exchange
    clean = normalize_symbol(instrument.tradingsymbol)
    rows = db.execute(
        select(SecuritySymbol.symbol, SecuritySymbol.valid_to).where(
            SecuritySymbol.security_id == security_id, SecuritySymbol.exchange == exchange
        )
    ).all()
    open_symbols = {symbol for symbol, valid_to in rows if valid_to is None}
    if not open_symbols or clean in open_symbols:
        return False
    if not any(symbol == clean for symbol, valid_to in rows if valid_to is not None):
        return False  # a symbol this security never had: an ordinary rename, followed as before
    tokens = [
        int(t)
        for t in db.scalars(
            select(SecurityAlias.external_id).where(
                SecurityAlias.security_id == security_id, SecurityAlias.provider == PROVIDER_KITE_TOKEN
            )
        )
    ]
    current = db.scalar(
        select(Instrument.id)
        .where(
            Instrument.exchange == exchange,
            Instrument.id != instrument.id,
            Instrument.instrument_token.in_(tokens),
            Instrument.tradingsymbol.in_(open_symbols),
        )
        .limit(1)
    )
    return current is not None


def _start(db: Session, security_id: int, instrument: Instrument) -> date:
    """When the symbol being set starts. The FIRST symbol row of a security is open-ended (EARLIEST): the day
    the sync saw the stock says nothing about when it began trading under that symbol. A later change (a
    rename seen now) starts today, in IST, and the old symbol runs up to the day before."""
    has_rows = db.scalar(
        select(SecuritySymbol.id)
        .where(SecuritySymbol.security_id == security_id, SecuritySymbol.exchange == instrument.exchange)
        .limit(1)
    )
    return EARLIEST if has_rows is None else datetime.now(IST).date()


def backfill_instruments(db: Session, *, exchange: str = "NSE", limit: int | None = None) -> dict[str, int]:
    """Give every equity instrument a security. Idempotent; an instrument it cannot place stays untouched.

    Returns counts: added (a security was made or linked now), unchanged (it already resolved), skipped (a
    conflict: left alone, never guessed). Also fills `instruments.security_id` when it is still empty.
    """
    counts = {"added": 0, "unchanged": 0, "skipped": 0}
    query = select(Instrument).where(Instrument.exchange == exchange, Instrument.instrument_type == "EQ")
    for instrument in db.scalars(query.order_by(Instrument.id).limit(limit)):
        before = resolve(db, token=str(instrument.instrument_token))
        try:
            with db.begin_nested():
                sid = ensure_for_instrument(db, instrument)
        except IdentityConflictError:
            counts["skipped"] += 1
            continue
        if instrument.security_id is None:
            instrument.security_id = sid
        counts["unchanged" if before == sid else "added"] += 1
    return counts
