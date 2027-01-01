"""Order history, cancel and broker sync.

There is deliberately NO endpoint that places an order here (Codex audit finding 2): the old
`POST /orders` skipped the entry risk checks, the kill switch, sizing and stop-loss. Every order is
placed by the scan / Brain approval path (`services/execution.py`) or, for the owner's real account,
by the separate My Holdings endpoints.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import Select, select

from swing_trade_ml.api.deps import DbSession, Principal, PrincipalDep, book_for
from swing_trade_ml.brokers import get_broker
from swing_trade_ml.core.enums import OrderStatus, TradingMode
from swing_trade_ml.db.models.trading import Order, Signal
from swing_trade_ml.schemas import MessageResponse, OrderOut
from swing_trade_ml.services import brain_score_privacy, portfolio, tester_paper

router = APIRouter(prefix="/orders", tags=["orders"])


def _readable(stmt: Select[Any], principal: Principal) -> Select[Any]:
    """Only the orders this caller may read: the account rule of the positions pages (`book_for`).

    Whoever may see the real account reads them all. Anyone else reads practice orders of their own book. An
    order whose strategy was deleted belongs to no known book, so it is left out for them too.
    """
    if principal.can_see_real_account:
        return stmt
    book = book_for(principal, "tester" if principal.is_tester else "all")
    in_book = tester_paper.only_tester if book == "tester" else portfolio.exclude_hand_books
    return stmt.where(
        Order.mode == TradingMode.PAPER, Order.strategy_id.is_not(None), in_book(Order.strategy_id)
    )


def _shown(db: DbSession, principal: Principal, order: Order) -> OrderOut:
    """A day's Brain signals are saved best score first, so their ids are the owner's only (V3-E-06)."""
    out = OrderOut.model_validate(order)
    if not principal.is_owner and order.signal_id is not None:
        signal = db.get(Signal, order.signal_id)
        if signal is not None and brain_score_privacy.is_brain_strategy(signal.strategy):
            out.signal_id = None
    return out


@router.get("", response_model=list[OrderOut])
def list_orders(
    db: DbSession,
    principal: PrincipalDep,
    order_status: str | None = Query(None, alias="status"),
    limit: int = Query(100, le=1000),
) -> list[OrderOut]:
    stmt = (
        select(Order)
        .where(Order.mode == get_broker().mode)
        .order_by(Order.placed_at.desc())
        .limit(limit)
    )
    if order_status:
        stmt = stmt.where(Order.status == order_status.upper())
    return [_shown(db, principal, o) for o in db.execute(_readable(stmt, principal)).scalars()]


@router.get("/{order_id}", response_model=OrderOut)
def get_order(order_id: int, db: DbSession, principal: PrincipalDep) -> OrderOut:
    order = db.scalar(_readable(select(Order).where(Order.id == order_id), principal))
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    return _shown(db, principal, order)


@router.post("/{order_id}/cancel", response_model=MessageResponse)
def cancel_order(order_id: int, db: DbSession) -> MessageResponse:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if not order.broker_order_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Order was never submitted")

    cancelled = get_broker().cancel_order(order.broker_order_id, db)
    if not cancelled:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Could not cancel — order is {order.status}",
        )
    order.status = OrderStatus.CANCELLED
    db.commit()
    return MessageResponse(message=f"Cancelled order {order.broker_order_id}")


@router.post("/sync", response_model=MessageResponse)
def sync_order_status(db: DbSession) -> MessageResponse:
    """Reconcile non-terminal orders against the broker.

    Live orders fill asynchronously, so the local status can lag — and until
    this runs, a newly-COMPLETE entry/exit order has no Position/Trade yet
    either (see execution.reconcile_pending_orders). Paper orders are already
    terminal on placement, so this is effectively a no-op for them. Also runs
    automatically every tick during market hours (job_reconcile_orders) —
    this endpoint exists for an on-demand check in between.
    """
    from swing_trade_ml.services.execution import reconcile_pending_orders

    counts = reconcile_pending_orders(db)
    return MessageResponse(
        message=f"Checked {counts['checked']} pending order(s)",
        detail=f"{counts['filled']} filled, {counts['failed']} failed, {counts['unchanged']} unchanged",
    )
