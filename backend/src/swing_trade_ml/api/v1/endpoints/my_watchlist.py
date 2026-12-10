"""My Watchlist: each signed-in person's own list of stocks (new look, wave 2).

Self-service on purpose (api/deps.py SELF_SERVICE_ROUTES): any signed-in person
may read and change THEIR OWN list, whatever their role or plan. Every handler
takes the user id from the credential (`_me`), never from the body or the path,
so nobody can see or change somebody else's list. The API key has no person
behind it and is refused.

This list is display only. It is not the bot's global watchlist
(`/instruments/watchlist`, `instruments.is_watchlisted`), and nothing in
trading, sizing, exits, limits or the brain reads it.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError

from swing_trade_ml.api.deps import SELF_SERVICE_NEEDS_PERSON, DbSession, Principal, get_principal
from swing_trade_ml.db.base import utcnow
from swing_trade_ml.db.models.groww import SOURCE_GROWW
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.session import User
from swing_trade_ml.db.models.trading import StockScore
from swing_trade_ml.db.models.user_watchlist import UserWatchlistItem, UserWatchlistSale
from swing_trade_ml.services import favourite_state, score_history, watchlist_identity
from swing_trade_ml.services import watchlist_tracker as tracker
from swing_trade_ml.services.groww import apply as groww_apply
from swing_trade_ml.services.groww import recommendation as groww_recommendation
from swing_trade_ml.services.groww import security as groww_security
from swing_trade_ml.services.identity import writer as identity_writer
from swing_trade_ml.services.identity.writer import IdentityConflictError

router = APIRouter(prefix="/me/watchlist", tags=["my-watchlist"])
log = structlog.get_logger(__name__)

#: At most this many stocks on one person's list at a time (removed ones do not count).
MAX_ITEMS = 50
#: The buy date can be moved back at most this far (the plan's horizon is 15 trading days).
MAX_BACKDATE_DAYS = 120
EXCHANGE = "NSE"
_SYMBOL = re.compile(r"^[A-Z0-9&_.\-]{1,32}$")


def _me(principal: Annotated[Principal, Depends(get_principal)]) -> User:
    """The signed-in person. The API key is refused: a shared machine key has no list of its own."""
    if principal.user is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SELF_SERVICE_NEEDS_PERSON)
    return principal.user


Me = Annotated[User, Depends(_me)]
PrincipalNow = Annotated[Principal, Depends(get_principal)]

#: Quantity and buy price of a Groww-linked row come from Groww (spec §6: not hand-editable).
FROM_GROWW = "This comes from Groww and updates on every sync."
NO_PENDING_SALE = "There is no unconfirmed sale for this stock."
TOO_MANY_SOLD = "That is more shares than Groww shows as sold."
PENDING_CHANGED = "The shares waiting to be confirmed have changed. Check the stock again before saving."


def _groww_linked(item: UserWatchlistItem) -> bool:
    return item.source == SOURCE_GROWW or item.groww_isin is not None


class RenamedNote(BaseModel):
    """The stock's symbol changed after this row was saved: the same stock, its history kept."""

    old_symbol: str
    new_symbol: str
    changed_on: date


class WatchlistItemOut(BaseModel):
    symbol: str
    name: str | None
    added_at: datetime
    removed_at: datetime | None
    note: str | None
    buy_price: float | None = None
    quantity: float | None = None
    #: What is true about this stock now (services/favourite_state.py): state, plain text, score if any.
    #: Only for stocks on the list now; left out when it could not be worked out. Never a trade word.
    favourite: dict | None = None
    #: Set when this stock's symbol changed after the row was saved ("ABC is now XYZ"). Read from the stock's
    #: symbol history by its permanent id; never set for anyone else's row.
    renamed: RenamedNote | None = None


class WatchlistOut(BaseModel):
    items: list[WatchlistItemOut]
    limit: int


class WatchlistAdd(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    note: str | None = Field(default=None, max_length=200)


class WatchlistPatch(BaseModel):
    buy_price: float | None = Field(default=None, gt=0)
    quantity: float | None = Field(default=None, gt=0, le=1e9)
    #: IST calendar date the person bought it. Null or omitted leaves the date as it is.
    bought_on: date | None = None
    note: str | None = Field(default=None, max_length=200)


class SoldBody(BaseModel):
    sell_price: float = Field(gt=0)
    #: IST calendar date it was sold. Omitted means today.
    sold_on: date | None = None
    #: Shares sold. Omitted: all of them (manual rows) or the shares Groww shows as gone (linked rows).
    quantity: float | None = Field(default=None, gt=0, le=1e9)
    #: Groww-linked rows: the unconfirmed shares the screen showed. When sent, the sale is refused (409) if
    #: that is no longer the count, so a retried request never takes a second bite of the same drop.
    pending_qty: float | None = Field(default=None, gt=0, le=1e9)


class InstrumentHit(BaseModel):
    symbol: str
    name: str | None


def _clean(symbol: str) -> str:
    s = symbol.strip().upper()
    if not _SYMBOL.match(s):
        raise HTTPException(422, "That is not a stock symbol.")
    return s


def _instrument(db: DbSession, symbol: str) -> Instrument | None:
    return db.execute(
        select(Instrument).where(
            Instrument.exchange == EXCHANGE,
            Instrument.tradingsymbol == symbol,
            Instrument.is_active.is_(True),
        )
    ).scalar_one_or_none()


def _names(db: DbSession, symbols: list[str]) -> dict[str, str | None]:
    if not symbols:
        return {}
    rows = db.execute(
        select(Instrument.tradingsymbol, Instrument.name).where(
            Instrument.exchange == EXCHANGE, Instrument.tradingsymbol.in_(symbols)
        )
    ).all()
    return dict(rows)


def _out(
    item: UserWatchlistItem, name: str | None, favourite: dict | None = None, renamed: dict | None = None
) -> WatchlistItemOut:
    return WatchlistItemOut(
        symbol=item.symbol, name=name, added_at=item.added_at,
        removed_at=item.removed_at,
        note=item.note,
        buy_price=item.buy_price,
        quantity=item.quantity,
        favourite=favourite,
        renamed=RenamedNote(**renamed) if renamed else None,
    )


def _states(db: DbSession, rows: list[UserWatchlistItem]) -> dict[str, dict]:
    """The favourite state of each active row. A failure leaves them out: no state beats a wrong one."""
    try:
        return favourite_state.read_states(db, rows)
    except Exception as exc:  # noqa: BLE001 - display only
        log.warning("my_watchlist.favourite_states_failed", error=str(exc))
        db.rollback()
        return {}


#: Daily-bar company shares are typed EQ; index rows (benchmark, sector indices, VIX) are typed INDEX.
_NOT_A_SHARE = "That is an index, not a company share."


def _is_share(inst: Instrument) -> bool:
    return inst.instrument_type in (None, "EQ")


def _security_of(db: DbSession, inst: Instrument) -> int | None:
    """The stock id of an instrument, through the identity writer (as score history and the ledger do).
    Any identity failure leaves it unknown: the list is display only, so it must never stop an add.
    The savepoint undoes rows the writer wrote before failing (set_symbol closes rows, then may raise)."""
    try:
        with db.begin_nested():
            return identity_writer.ensure_for_instrument(db, inst)
    except (IdentityConflictError, ValueError) as exc:
        log.warning("my_watchlist.identity_conflict", symbol=inst.tradingsymbol, error=str(exc))
        return None


def _mine(db: DbSession, me: User, symbol: str) -> UserWatchlistItem | None:
    return db.execute(
        select(UserWatchlistItem).where(
            UserWatchlistItem.user_id == me.id, UserWatchlistItem.symbol == symbol
        )
    ).scalar_one_or_none()


def _renames(db: DbSession, rows: list[UserWatchlistItem]) -> dict[int, dict]:
    """The "renamed" notes of the list. A failure leaves them out: no note beats a wrong one."""
    try:
        return watchlist_identity.renames_for(db, rows)
    except Exception as exc:  # noqa: BLE001 - display only
        log.warning("my_watchlist.renames_failed", error=str(exc))
        db.rollback()
        return {}


@router.get("", response_model=WatchlistOut)
def my_watchlist(db: DbSession, me: Me) -> WatchlistOut:
    """The caller's own list: stocks on it (newest first), then removed ones."""
    rows = list(
        db.execute(
            select(UserWatchlistItem)
            .where(UserWatchlistItem.user_id == me.id)
            .order_by(UserWatchlistItem.removed_at.is_not(None), UserWatchlistItem.added_at.desc())
        ).scalars()
    )
    names = watchlist_identity.names_for(db, rows)  # by stock id, so a symbol change keeps the company (#476)
    states = _states(db, rows)
    renames = _renames(db, rows)
    items = [_out(r, names.get(r.id), states.get(r.symbol), renames.get(r.id)) for r in rows]
    return WatchlistOut(items=items, limit=MAX_ITEMS)


@router.get("/search", response_model=list[InstrumentHit])
def search_stocks(db: DbSession, me: Me, q: str = Query(min_length=1, max_length=32)) -> list[InstrumentHit]:
    """Stocks to add, by symbol or company name (NSE, active only). Names and symbols only."""
    upper = q.strip().upper()
    if not upper:
        return []
    like = upper.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    starts = Instrument.tradingsymbol.ilike(f"{like}%", escape="\\")
    watched = Instrument.is_watchlisted.is_(True)
    priority = case(
        (Instrument.tradingsymbol == upper, 0), (starts & watched, 1), (starts, 2), (watched, 3), else_=4
    )
    rows = db.execute(
        select(Instrument.tradingsymbol, Instrument.name)
        .where(
            Instrument.exchange == EXCHANGE,
            Instrument.is_active.is_(True),
            or_(Instrument.instrument_type.is_(None), Instrument.instrument_type == "EQ"),
            starts | Instrument.name.ilike(f"%{like}%", escape="\\"),
        )
        .order_by(priority, Instrument.tradingsymbol)
        .limit(8)
    ).all()
    return [InstrumentHit(symbol=s, name=n) for s, n in rows]


@router.post("", response_model=WatchlistItemOut, status_code=status.HTTP_201_CREATED)
def add_stock(body: WatchlistAdd, db: DbSession, me: Me) -> WatchlistItemOut:
    """Put a stock on the caller's own list (or back on it, if it was removed)."""
    symbol = _clean(body.symbol)
    inst = _instrument(db, symbol)
    if inst is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{symbol} is not a stock we know on the NSE.")
    if not _is_share(inst):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, _NOT_A_SHARE)
    item = _mine(db, me, symbol)
    if item is not None and item.removed_at is None:
        return _out(item, inst.name, _states(db, [item]).get(symbol))  # already on the list: nothing to do
    security_id = _security_of(db, inst)
    if security_id is not None:
        same = watchlist_identity.active_row_for_security(db, me.id, security_id, other_than=symbol)
        if same is not None:  # one company, one entry, even after its symbol changed (#476)
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"This company is already on your list as {same.symbol} (its symbol changed to {symbol}).",
            )
    count = db.execute(
        select(func.count())
        .select_from(UserWatchlistItem)
        .where(UserWatchlistItem.user_id == me.id, UserWatchlistItem.removed_at.is_(None))
    ).scalar_one()
    if count >= MAX_ITEMS:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Your list is full ({MAX_ITEMS} stocks). Remove one to add another."
        )
    note = body.note.strip() if body.note and body.note.strip() else None
    if item is None:
        item = UserWatchlistItem(
            user_id=me.id, symbol=symbol, added_at=utcnow(), note=note, security_id=security_id
        )
        try:
            with db.begin_nested():  # a savepoint: losing a race must not poison the rest of the request
                db.add(item)
                db.flush()
        except IntegrityError:
            # Two first-time adds of the same stock at once: the other one won. It is on the list: done.
            item = _mine(db, me, symbol)
            if item is None:
                raise
            if item.removed_at is None:
                return _out(item, inst.name, _states(db, [item]).get(symbol))
            item.removed_at = None
            item.note = note
            item.security_id = item.security_id or security_id
    else:
        item.removed_at = None
        item.added_at = utcnow()
        item.note = note
        item.security_id = item.security_id or security_id
    db.commit()
    db.refresh(item)
    return _out(item, inst.name, _states(db, [item]).get(symbol))


@router.delete("/{symbol}", response_model=WatchlistItemOut)
def remove_stock(symbol: str, db: DbSession, me: Me) -> WatchlistItemOut:
    """Take a stock off the caller's own list. Kept under "Removed"; adding it again brings it back."""
    sym = _clean(symbol)
    item = _mine(db, me, sym)
    if item is None or item.removed_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{sym} is not on your list.")
    item.removed_at = utcnow()
    db.commit()
    db.refresh(item)
    return _out(item, watchlist_identity.names_for(db, [item]).get(item.id))


@router.patch("/{symbol}", response_model=WatchlistItemOut)
def update_stock(symbol: str, body: WatchlistPatch, db: DbSession, me: Me) -> WatchlistItemOut:
    """Set or clear your own Groww buy price and/or note. Only fields you send change."""
    sym = _clean(symbol)
    item = _mine(db, me, sym)
    if item is None or item.removed_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{sym} is not on your list.")
    if _groww_linked(item) and ({"buy_price", "quantity"} & body.model_fields_set):
        raise HTTPException(status.HTTP_409_CONFLICT, FROM_GROWW)
    if "buy_price" in body.model_fields_set:
        item.buy_price = body.buy_price
    if "quantity" in body.model_fields_set:
        item.quantity = body.quantity
    if "bought_on" in body.model_fields_set and body.bought_on is not None:
        today = datetime.now(tracker.IST).date()
        if body.bought_on > today:
            raise HTTPException(422, "The buy date cannot be in the future.")
        if body.bought_on < today - timedelta(days=MAX_BACKDATE_DAYS):
            raise HTTPException(422, f"The buy date cannot be more than {MAX_BACKDATE_DAYS} days ago.")
        item.added_at = datetime.combine(body.bought_on, datetime.min.time(), tzinfo=tracker.IST)
    if "note" in body.model_fields_set:
        item.note = body.note.strip() if body.note and body.note.strip() else None
    db.commit()
    db.refresh(item)
    return _out(item, watchlist_identity.names_for(db, [item]).get(item.id))


def _iso(value: datetime | None) -> str | None:
    """Timezone-aware ISO time (the screen converts to IST); a naive value is taken as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _with_groww(out: dict, db: DbSession, principal: Principal) -> dict:
    """Add the Groww connection status, for the Groww account owner only (key omitted for anyone else)."""
    from swing_trade_ml.api.v1.endpoints.groww import is_groww_owner, status_payload

    if principal.can_see_real_account and is_groww_owner(db, principal):
        out["groww"] = status_payload(db)
    return out


def _brain_reviews(db: DbSession, principal: Principal, rows: list[UserWatchlistItem]) -> dict | None:
    """The newest Brain review per row (#388 phase 2), for the Groww account owner only; None for
    anyone else (the key is then left out of every item)."""
    from swing_trade_ml.api.v1.endpoints.groww import is_groww_owner
    from swing_trade_ml.db.models.groww_review import GrowwBrainReview

    if not (principal.can_see_real_account and is_groww_owner(db, principal)):
        return None
    newest = (
        select(GrowwBrainReview)
        .where(GrowwBrainReview.item_id.in_([r.id for r in rows]))
        .order_by(GrowwBrainReview.item_id, GrowwBrainReview.session_date.desc())
        .distinct(GrowwBrainReview.item_id)
    )
    return {r.item_id: r for r in db.execute(newest).scalars()}


def _review_out(review) -> dict:
    return {
        "word": review.word,
        "reasons": list(review.reasons or []),
        "session_date": review.session_date.isoformat(),
        "market_mode": review.market_mode,
    }


@router.get("/outcomes")
def my_saved_idea_outcomes(db: DbSession, me: Me) -> dict:
    """How the caller's saved ideas turned out (read only, history): the tracker's plan rule on stored closes, with
    the evidence at save. Only the caller's own list; never why, never a made-up outcome."""
    from swing_trade_ml.services import saved_idea_outcomes

    return saved_idea_outcomes.build(db, me.id)


@router.get("/tracker")
def my_tracker(db: DbSession, me: Me, principal: PrincipalNow) -> dict:
    """Read-only tracker over the caller's ACTIVE stocks (newest first). Display only."""
    rows = list(
        db.execute(
            select(UserWatchlistItem)
            .where(UserWatchlistItem.user_id == me.id, UserWatchlistItem.removed_at.is_(None))
            .order_by(UserWatchlistItem.added_at.desc())
        ).scalars()
    )
    if not rows:
        empty = {"as_of": None, "horizon_days": tracker.HORIZON_DAYS, "items": []}
        return _with_groww(empty, db, principal)
    inst = {
        t: (i, n)
        for i, t, n in db.execute(
            select(Instrument.id, Instrument.tradingsymbol, Instrument.name).where(
                Instrument.exchange == EXCHANGE, Instrument.tradingsymbol.in_([r.symbol for r in rows])
            )
        ).all()
    }
    ids = [i for i, _ in inst.values()]
    since = tracker.ist_date(min(r.added_at for r in rows)) - timedelta(days=10)
    since_ts = datetime.combine(since, datetime.min.time(), tzinfo=tracker.IST)
    candles: dict[int, list[tuple[date, float]]] = {}
    for iid, ts, close in db.execute(
        select(Candle.instrument_id, Candle.ts, Candle.close)
        .where(Candle.instrument_id.in_(ids), Candle.interval == "day", Candle.ts >= since_ts)
        .order_by(Candle.instrument_id, Candle.ts)
    ).all():
        candles.setdefault(iid, []).append((tracker.ist_date(ts), close))
    by_stock: dict[int, list[StockScore]] = {}
    for row in db.execute(
        select(StockScore)
        .where(StockScore.instrument_id.in_(ids), StockScore.as_of >= since)
        .order_by(StockScore.instrument_id, StockScore.as_of)
    ).scalars():
        by_stock.setdefault(row.instrument_id, []).append(row)
    # One model per stock, so another model's score never reads as this stock's own change.
    scores: dict[int, list[tuple[date, float]]] = {
        iid: [(r.as_of, tracker.points(r.score)) for r in score_history.one_model_rows(rows)]
        for iid, rows in by_stock.items()
    }
    items = []
    states = _states(db, rows)
    reviews = _brain_reviews(db, principal, rows)
    # Pending sales for every linked row: one read of the sales and one of the history, not one per row.
    # The caller's sales of these stocks, read once: for the pending counts and for "half already sold" (a
    # recorded sale of the stock bought on the same day) in the action.
    sales = db.execute(
        select(
            UserWatchlistSale.user_id,
            UserWatchlistSale.symbol,
            UserWatchlistSale.quantity,
            UserWatchlistSale.created_at,
            UserWatchlistSale.bought_on,
        ).where(UserWatchlistSale.user_id == me.id, UserWatchlistSale.symbol.in_([r.symbol for r in rows]))
    ).all()
    pending = groww_apply.pending_sale_qty_for(
        db, [r for r in rows if _groww_linked(r)], sales=[tuple(s)[:4] for s in sales]
    )
    half_sold = {(s.symbol, s.bought_on) for s in sales}
    for r in rows:
        iid, name = inst.get(r.symbol, (None, None))
        item = tracker.build_item(
            symbol=r.symbol,
            name=name,
            added_at=r.added_at,
            note=r.note,
            buy_price=r.buy_price,
            quantity=r.quantity,
            candles=candles.get(iid, []),
            scores=scores.get(iid, []),
            today=tracker.today_ist(),
            buy_date_known=r.buy_date_known,
        )
        if iid is None and item["last_price"] is None:
            item["price_missing"] = tracker.NOT_MATCHED
        item["source"] = r.source
        item["rec_state"] = r.rec_state
        item.update(groww_recommendation.research_label(db, r.rec_brain_decision_id, r.rec_signal_id))
        item["held_state"] = r.held_state
        item["favourite"] = states.get(r.symbol)
        item["groww_synced_at"] = _iso(r.groww_synced_at)
        item["security_unresolved"], item["security_unresolved_reason"] = _identity_state(db, r)
        item["pending_sale_qty"] = pending.get(r.id) if _groww_linked(r) else None
        if reviews is not None:
            review = reviews.get(r.id)
            fits = review is not None and review.buy_date == tracker.ist_date(r.added_at)
            item["brain_review"] = _review_out(review) if fits else None
        word = (item.get("brain_review") or {}).get("word")
        held = r.held_state != "not_held" and (r.quantity or 0) > 0
        item["action"] = (
            tracker.next_action(
                ret=item["return_pct"],
                day_number=item["day_number"],
                quantity=r.quantity,
                half_sold=(r.symbol, tracker.ist_date(r.added_at)) in half_sold,
                brain_word=word,
                score_first=item["score_first"],
                score_today=item["score_today"],
            )
            if held
            else None
        )
        items.append(item)
    last_dates = [c[-1][0] for c in candles.values() if c]
    as_of = max(last_dates).isoformat() if last_dates else None
    held_rows = [{**i, "held": i["action"] is not None} for i in items]
    out = {
        "as_of": as_of,
        "horizon_days": tracker.HORIZON_DAYS,
        "items": items,
        "totals": tracker.totals(held_rows, as_of),
    }
    return _with_groww(out, db, principal)


def _identity_state(db: DbSession, r: UserWatchlistItem) -> tuple[bool, str | None]:
    """(unresolved, reason) for a Groww row (#715 G1): unresolved = linked to Groww and no security_id. The
    reason ("not_recognised" | "conflict") is worked out here, not stored. Manual rows are never flagged."""
    if r.security_id is not None or not _groww_linked(r):
        return False, None
    return True, groww_security.explain(db, isin=r.groww_isin, symbol=r.symbol)[1]


def _sale_out(db: DbSession, sales: list[UserWatchlistSale]) -> list[dict]:
    names = _names(db, [s.symbol for s in sales])
    return [
        tracker.sale_record(
            symbol=s.symbol,
            name=names.get(s.symbol),
            bought_on=s.bought_on,
            entry_price=s.entry_price,
            entry_source=s.entry_source,
            quantity=s.quantity,
            sell_price=s.sell_price,
            sold_on=s.sold_on,
        )
        for s in sales
    ]


@router.post("/{symbol}/sold")
def mark_sold(symbol: str, body: SoldBody, db: DbSession, me: Me) -> dict:
    """Record that you sold this stock in Groww: it leaves the tracker and its result is kept under
    "Sold records". Nothing is sold by the app. The entry price is your Groww price, or the close on
    the day you added it.

    A Groww-linked stock is a confirmation of the sale Groww showed: it needs shares Groww shows as
    gone (409 otherwise, so a retry never records it twice), the sale is recorded for the shares
    sold (sent, at most the shares gone; else all of them) and the stock stays on the list; the
    next sync decides whether it is still held."""
    sym = _clean(symbol)
    item = _mine(db, me, sym)
    if item is None or item.removed_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{sym} is not on your list.")
    linked = _groww_linked(item)
    pending = groww_apply.pending_sale_qty(db, item) if linked else None
    if linked:
        # Only a drop Groww showed can be confirmed, and only once (a retry finds nothing pending).
        if pending is None:
            raise HTTPException(status.HTTP_409_CONFLICT, NO_PENDING_SALE)
        if body.pending_qty is not None and abs(body.pending_qty - pending) > 1e-9:
            raise HTTPException(status.HTTP_409_CONFLICT, PENDING_CHANGED)
        if body.quantity is not None and body.quantity > pending + 1e-9:
            raise HTTPException(status.HTTP_409_CONFLICT, TOO_MANY_SOLD)
        # The sale is of the holding Groww showed as gone: a later re-buy reset the row's date and price.
        added_at, buy_price = groww_apply.holding_before_last_drop(db, item)
    else:
        added_at, buy_price = item.added_at, item.buy_price
    today = tracker.today_ist()
    bought_on = tracker.ist_date(added_at)
    sold_on = body.sold_on or today
    if sold_on > today:
        raise HTTPException(422, "The sell date cannot be in the future.")
    if sold_on < bought_on:
        raise HTTPException(422, "The sell date cannot be before the buy date.")
    # Zero is a real cost on a Groww row (bonus shares); a typed price is always above zero.
    has_price = buy_price is not None and (buy_price > 0 or (linked and buy_price == 0))
    entry, source = buy_price, "your_price" if has_price else None
    if source is None:
        iid = db.execute(
            select(Instrument.id).where(Instrument.exchange == EXCHANGE, Instrument.tradingsymbol == sym)
        ).scalar_one_or_none()
        since_ts = datetime.combine(bought_on, datetime.min.time(), tzinfo=tracker.IST)
        closes = [
            (tracker.ist_date(ts), close)
            for ts, close in db.execute(
                select(Candle.ts, Candle.close)
                .where(Candle.instrument_id == iid, Candle.interval == "day", Candle.ts >= since_ts)
                .order_by(Candle.ts)
            ).all()
        ]
        entry, source, _ = tracker.pick_entry(bought_on, None, closes)
    if entry is None or source is None:
        raise HTTPException(422, "Add the price you paid first, so the result can be worked out.")
    if body.quantity is not None:
        qty = body.quantity
    elif linked:
        qty = pending
    else:
        qty = item.quantity
    sale = UserWatchlistSale(
        user_id=me.id,
        symbol=sym,
        bought_on=bought_on,
        entry_price=float(entry),
        entry_source=source,
        quantity=qty,
        sell_price=body.sell_price,
        sold_on=sold_on,
    )
    db.add(sale)
    if not linked:
        item.removed_at = utcnow()
    db.commit()
    db.refresh(sale)
    return _sale_out(db, [sale])[0]


@router.get("/sold")
def my_sold(db: DbSession, me: Me) -> dict:
    """Sold records, newest sale first. Display only."""
    sales = list(
        db.execute(
            select(UserWatchlistSale)
            .where(UserWatchlistSale.user_id == me.id)
            .order_by(UserWatchlistSale.sold_on.desc(), UserWatchlistSale.id.desc())
        ).scalars()
    )
    return {"items": _sale_out(db, sales)}
