"""Groww holdings sync: Refresh, status, and the owner's stock-matching screen.

Only the Groww account owner (the first name in REAL_ACCOUNT_USERS, with the owner role) may use any
route here, reads included (`require_groww_owner`, owner decision D2): the Groww Tracker holds that person's
own real shares. Everyone else, a second real-account owner included, gets 403 before any other answer, and
when no such account exists a signed-in person is refused too. The legacy shared API key is the owner's by
design.
Display/tracking only: nothing here places or changes an order, and nothing in trading, sizing, exits or the
brain reads it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import DbSession, Principal, require_real_account
from swing_trade_ml.db.base import utcnow
from swing_trade_ml.db.models.groww import (
    MATCH_CONFIRMED,
    MATCH_NEEDS,
    SYNC_COMPLETE,
    SYNC_PARTIAL,
    GrowwHolding,
    GrowwSync,
)
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem
from swing_trade_ml.services import watchlist_tracker as tracker
from swing_trade_ml.services.groww import apply as groww_apply
from swing_trade_ml.services.groww import client as groww_client
from swing_trade_ml.services.groww import importer as groww_importer
from swing_trade_ml.services.groww import pnl_report as groww_pnl
from swing_trade_ml.services.groww import reconcile as groww_reconcile
from swing_trade_ml.services.groww import report as groww_report
from swing_trade_ml.services.groww import sync as groww_sync

Owner = Annotated[Principal, Depends(require_real_account)]

#: Refresh at most once a minute (spec §6 Connection).
REFRESH_EVERY = timedelta(seconds=60)
NOT_CONFIGURED = "Groww is not connected yet. Add the Groww keys on the server first."
NO_OWNER = "No owner account was found to update."
NOT_GROWW_OWNER = "Only the Groww account owner can do this."
TOO_SOON = "Groww was refreshed less than a minute ago. Try again soon."


def iso(value: datetime | None) -> str | None:
    """Timezone-aware ISO time (the screen converts to IST). A naive value is taken as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def is_groww_owner(db: Session, principal: Principal) -> bool:
    """True for the Groww account owner (groww_sync.owner_user_id) and for the legacy shared API key, which
    is the owner's by design. Any other person, a second real-account owner included, is not; with no Groww
    owner account found, no signed-in person is."""
    if principal.user is None:
        return True
    return principal.user.id == groww_sync.owner_user_id(db)


def require_groww_owner(db: DbSession, principal: Owner) -> None:
    """One check for every /groww route, reads included. It runs before any handler, so a refusal never
    depends on (or reveals) the connection state: no 409, 429 or 503 comes first."""
    if not is_groww_owner(db, principal):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_GROWW_OWNER)


router = APIRouter(
    prefix="/groww",
    tags=["groww"],
    dependencies=[Depends(require_real_account), Depends(require_groww_owner)],
)


def status_payload(db: Session) -> dict:
    """The Groww connection status the tracker and the status route share."""
    latest = db.scalar(select(GrowwSync).order_by(GrowwSync.id.desc()).limit(1))
    success = db.scalar(
        select(GrowwSync).where(GrowwSync.status == SYNC_COMPLETE).order_by(GrowwSync.id.desc()).limit(1)
    )
    return {
        "configured": groww_client.is_configured(),
        "last_success_at": iso(success.finished_at) if success else None,
        "last_status": latest.status if latest else None,
        "last_attempt_at": iso(latest.started_at) if latest else None,
        "last_sync_id": latest.id if latest else None,
        # #685: what the last good sync brought in. A failed sync after it keeps these (the prior good
        # snapshot is still what the tracker shows).
        "holdings_count": success.holdings_count if success else None,
        "fills_status": success.fills_status if success else None,
        "fills_count": success.fills_count if success else None,
    }


def _user_id(db: Session, principal: Principal) -> int:
    """The one tracker Groww writes go to: the Groww account owner's (groww_sync.owner_user_id),
    the same one the 15:35 job updates. Nobody else may use any Groww route, reads included (D2)."""
    uid = groww_sync.owner_user_id(db)
    if uid is None:
        raise HTTPException(status.HTTP_409_CONFLICT, NO_OWNER)
    if principal.user is not None and principal.user.id != uid:
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_GROWW_OWNER)
    return uid


class MatchBody(BaseModel):
    instrument_id: int


@router.post("/sync")
def refresh(db: DbSession, principal: Owner) -> dict:
    """Refresh now: fetch Groww holdings and, if the result is complete, update the tracker."""
    if not groww_client.is_configured():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_CONFIGURED)
    last_started = db.scalar(select(GrowwSync.started_at).order_by(GrowwSync.id.desc()).limit(1))
    if last_started is not None:
        if last_started.tzinfo is None:
            last_started = last_started.replace(tzinfo=UTC)
        if utcnow() - last_started < REFRESH_EVERY:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, TOO_SOON)
    user_id = _user_id(db, principal)
    try:
        sync = groww_sync.run_sync(db, user_id=user_id, trigger="manual")
    except groww_sync.SyncAlreadyRunning:
        raise HTTPException(status.HTTP_409_CONFLICT, "already refreshing") from None
    return {
        "status": sync.status,
        "holdings_count": sync.holdings_count,
        "finished_at": iso(sync.finished_at),
    }


@router.get("/status")
def groww_status(db: DbSession) -> dict:
    return status_payload(db)


@router.get("/matching")
def matching(db: DbSession) -> dict:
    """Stocks from the latest stored Groww result that still need the owner's OK."""
    latest = db.scalar(
        select(GrowwSync)
        .where(GrowwSync.status.in_((SYNC_COMPLETE, SYNC_PARTIAL)))
        .order_by(GrowwSync.id.desc())
        .limit(1)
    )
    if latest is None:
        return {"items": [], "without_isin": 0}
    all_rows = list(
        db.scalars(
            select(GrowwHolding)
            .where(GrowwHolding.sync_id == latest.id, GrowwHolding.match_state != MATCH_CONFIRMED)
            .order_by(GrowwHolding.trading_symbol, GrowwHolding.id)
        )
    )
    # A row with no ISIN cannot be matched (the match is saved by ISIN): it is left out and counted.
    rows = [r for r in all_rows if (r.isin or "").strip()]
    confirmed = list(
        db.scalars(
            select(GrowwHolding)
            .where(
                GrowwHolding.sync_id == latest.id,
                GrowwHolding.match_state == MATCH_CONFIRMED,
                GrowwHolding.instrument_id.is_not(None),
            )
            .order_by(GrowwHolding.trading_symbol, GrowwHolding.id)
        )
    )
    ids = {r.instrument_id for r in [*rows, *confirmed] if r.instrument_id is not None}
    symbols = (
        dict(db.execute(select(Instrument.id, Instrument.tradingsymbol).where(Instrument.id.in_(ids))).all())
        if ids
        else {}
    )
    # Confirmed rows that share one stock are applied to none of them (apply.apply_sync): they still need the
    # owner, so they are listed as needing a match, with the stock they clash on.
    by_symbol: dict[str, list[GrowwHolding]] = {}
    for r in confirmed:
        if r.instrument_id in symbols and (r.isin or "").strip():
            by_symbol.setdefault(symbols[r.instrument_id], []).append(r)
    clashes = [(sym, r) for sym, group in by_symbol.items() if len(group) > 1 for r in group]
    items = [
        {
            "isin": r.isin,
            "trading_symbol": r.trading_symbol,
            "quantity": r.quantity,
            "average_price": r.average_price,
            "match_state": r.match_state,
            "suggested_symbol": symbols.get(r.instrument_id),
            "suggested_instrument_id": r.instrument_id if r.instrument_id in symbols else None,
            "conflict_symbol": None,
        }
        for r in rows
    ] + [
        {
            "isin": r.isin,
            "trading_symbol": r.trading_symbol,
            "quantity": r.quantity,
            "average_price": r.average_price,
            "match_state": MATCH_NEEDS,
            "suggested_symbol": None,
            "suggested_instrument_id": None,
            "conflict_symbol": sym,
        }
        for sym, r in clashes
    ]
    return {"items": items, "without_isin": len(all_rows) - len(rows)}


@router.get("/reconcile")
def reconcile(db: DbSession, principal: Owner) -> dict:
    """#685: each Groww holding next to what the tracker shows, and why they differ. Read-only."""
    user_id = _user_id(db, principal)
    linked = list(
        db.scalars(
            select(UserWatchlistItem).where(
                UserWatchlistItem.user_id == user_id,
                UserWatchlistItem.removed_at.is_(None),
                UserWatchlistItem.groww_isin.is_not(None),
            )
        )
    )
    pending = groww_apply.pending_sale_qty_for(db, linked)
    return groww_reconcile.reconcile(db, user_id=user_id, today=tracker.today_ist(), pending=pending)


@router.get("/report")
def report(
    db: DbSession,
    principal: Owner,
    period: str = "30d",
    start: date | None = None,
    end: date | None = None,
    link: str | None = None,
) -> dict:
    """#688: realized profit on the owner's Groww sales for a period (sale date, IST), with estimated charges.
    `link` = linked | unlinked | unresolved narrows the list. Read-only."""
    try:
        first, last = groww_report.resolve_period(period, tracker.today_ist(), start, end)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Pick a valid period.") from None
    if link not in (None, "", "all", *groww_report.LINK_STATES):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown link filter.")
    return groww_report.build_report(
        db, user_id=_user_id(db, principal), start=first, end=last, link=link, period_key=period
    )


@router.post("/matching/confirm-all")
def confirm_all(db: DbSession, principal: Owner) -> dict:
    """Accept every suggested match at once."""
    count = groww_apply.confirm_all_suggested(db, user_id=_user_id(db, principal))
    db.commit()
    return {"confirmed": count}


@router.post("/matching/{isin}")
def confirm_one(isin: str, body: MatchBody, db: DbSession, principal: Owner) -> dict:
    """The owner says which stock this Groww holding is. Saved for every future sync."""
    try:
        groww_apply.confirm_match(
            db, user_id=_user_id(db, principal), isin=isin.strip().upper(), instrument_id=body.instrument_id
        )
    except ValueError:  # raised before anything is written
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That stock was not found.") from None
    db.commit()
    return {"isin": isin.strip().upper(), "instrument_id": body.instrument_id}


@router.post("/syncs/{sync_id}/confirm-empty")
def confirm_empty(sync_id: int, db: DbSession, principal: Owner) -> dict:
    """The owner confirms "I hold nothing in Groww": the empty result is applied. It holds the refresh lock
    from the newer-sync check to the commit, so a refresh cannot store holdings in between."""
    user_id = _user_id(db, principal)
    try:
        with groww_sync.refresh_lock():
            try:
                groww_apply.confirm_empty(db, user_id=user_id, sync_id=sync_id)
            except ValueError as exc:  # raised before anything is written
                if "newer" in str(exc):
                    msg = "A newer Groww refresh exists. Only the latest empty result can be confirmed."
                else:
                    msg = "This Groww result is not an empty one waiting for your OK."
                raise HTTPException(status.HTTP_409_CONFLICT, msg) from None
            db.commit()
    except groww_sync.SyncAlreadyRunning:
        raise HTTPException(status.HTTP_409_CONFLICT, "already refreshing") from None
    return {"sync_id": sync_id, "status": SYNC_COMPLETE}


# --- #687: trade history backfill from an exported report, and Trade Activity -------------------------


def _read_upload(file: UploadFile) -> bytes:
    raw = file.file.read(groww_importer.MAX_BYTES + 1)
    if len(raw) > groww_importer.MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "The file is too large (limit 5 MB).")
    return raw


@router.get("/pnl")
def pnl(db: DbSession, principal: Owner) -> dict:
    """The uploaded Groww P&L report: its totals and every completed trade (#715)."""
    return groww_pnl.load(db, user_id=_user_id(db, principal))


@router.post("/pnl/upload")
def pnl_upload(db: DbSession, principal: Owner, file: Annotated[UploadFile, File()]) -> dict:
    """Read a Groww Stocks P&L report and keep its completed trades. Re-uploading never counts twice."""
    user_id = _user_id(db, principal)
    raw = file.file.read(groww_pnl.MAX_BYTES + 1)
    if len(raw) > groww_pnl.MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "The file is too large (limit 5 MB).")
    try:
        report = groww_pnl.parse(raw)
    except groww_pnl.ReportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    result = groww_pnl.store(db, user_id=user_id, report=report)
    db.commit()
    return result


@router.post("/import/preview")
def import_preview(db: DbSession, principal: Owner, file: Annotated[UploadFile, File()]) -> dict:
    """Read an exported Groww trade report and say what applying it would do. Writes nothing."""
    user_id = _user_id(db, principal)
    try:
        return groww_importer.run_import(
            db, user_id=user_id, raw=_read_upload(file), file_name=file.filename, token=None
        )
    except groww_importer.ImportFileError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None


@router.post("/import/apply")
def import_apply(
    db: DbSession, principal: Owner, file: Annotated[UploadFile, File()], token: Annotated[str, Form()]
) -> dict:
    """Apply the report exactly as the preview showed it (`token` is the preview's). A changed file, or fills
    that changed since the preview, are refused with nothing written. Held under the refresh lock so a live
    sync cannot interleave."""
    user_id = _user_id(db, principal)
    raw = _read_upload(file)
    try:
        with groww_sync.refresh_lock():
            return groww_importer.run_import(
                db, user_id=user_id, raw=raw, file_name=file.filename, token=token
            )
    except groww_sync.SyncAlreadyRunning:
        raise HTTPException(status.HTTP_409_CONFLICT, "already refreshing") from None
    except groww_importer.ImportFileError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    except groww_importer.ChangedSincePreview:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The file or your trades changed since the preview. Preview it again."
        ) from None


@router.get("/trades")
def trades(db: DbSession, limit: int = 200) -> dict:
    """Trade Activity: stock, time, side, quantity, price, where it came from, and the advice it followed."""
    return {"items": groww_importer.trade_list(db, limit=max(1, min(limit, 500)))}
