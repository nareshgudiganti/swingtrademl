"""Finish sales that a restart cut off half way (TM-101, #1234).

execution.close_position saves a sale in steps: the order (PENDING), the broker's answer (COMPLETE), then the
trade together with the position. A worker that stops in between leaves one of two traces, and nothing else
looks for them:

- PENDING without a broker id. In paper mode nothing was sold, so the order is marked failed and the
  position's own checks go on. With real money the broker may have the order: it is never sold again, and the
  owner is asked to look.
- COMPLETE without `filled_at`, which is saved only together with the trade. The shares are sold but not
  booked, so the sale is booked now, at the price saved with it. No order is sent.

This runs in the stop-loss job, before the check (workers/jobs.job_check_exits): at worker start and every
minute. It never places an order. Only orders older than EXIT_CLAIM_TTL are touched, because a younger one may
still be busy in another process; a slower one finds out in close_position that its order was settled here.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from swing_trade_ml.brokers.base import OrderResult
from swing_trade_ml.core.enums import OrderStatus, PositionStatus, TradingMode, TransactionType
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Order, Position
from swing_trade_ml.services import execution

log = get_logger(__name__)


def finish(db: Session) -> None:
    """Settle every sale that was cut off. One that fails is logged and does not stop the others."""
    never_answered = and_(Order.status == OrderStatus.PENDING, func.coalesce(Order.broker_order_id, "") == "")
    ids = db.scalars(
        select(Order.id)
        .join(Position, Position.id == Order.position_id)
        .where(
            Order.transaction_type == TransactionType.SELL,
            Order.placed_at <= datetime.now(UTC) - execution.EXIT_CLAIM_TTL,
            or_(never_answered, and_(execution._is_unbooked_sale(), Position.status == PositionStatus.OPEN)),
        )
        .order_by(Order.id)
    ).all()
    db.commit()
    for order_id in ids:
        try:
            _settle(db, order_id)
        except Exception:
            log.exception("unfinished_sales.failed", order_id=order_id)
            db.rollback()


def _settle(db: Session, order_id: int) -> None:
    order = db.get(Order, order_id)
    db.refresh(order, with_for_update=True)  # its seller may have finished it since it was listed
    if order.status == OrderStatus.COMPLETE and order.filled_at is None and order.average_price:
        _book(db, order)
    elif (
        order.status == OrderStatus.PENDING and not order.broker_order_id and order.mode == TradingMode.PAPER
    ):
        _give_up(db, order)
    elif order.filled_at is None and order.status in (OrderStatus.PENDING, OrderStatus.COMPLETE):
        db.commit()
        _ask_the_owner(db, order)
    db.commit()


def _book(db: Session, order: Order) -> None:
    """Close the position, or the part sold, as the sale itself would have. Sends the usual message."""
    order.filled_at = order.placed_at  # the time close_position gives the trade
    result = OrderResult(
        broker_order_id=order.broker_order_id or "",
        status=OrderStatus.COMPLETE,
        filled_quantity=order.filled_quantity or order.quantity,
        average_price=order.average_price,
        brokerage=order.brokerage,
        taxes=order.taxes,
    )
    execution._finish_reconciled_order(db, order, result)
    log.warning("unfinished_sales.booked", order_id=order.id, position_id=order.position_id)


def _give_up(db: Session, order: Order) -> None:
    order.status = OrderStatus.REJECTED
    order.status_message = "Not filled: this practice sale was cut off half way by a restart."
    db.commit()
    log.warning("unfinished_sales.gave_up", order_id=order.id, position_id=order.position_id)
    if _still_open(db, order):
        execution.notifier.send_sync(
            f"⚠️ <b>Practice sale did not finish · {_symbol(db, order)}</b>\n"
            f"A restart cut it off, so nothing was sold. The {order.quantity:,} shares are still held, and "
            "their stop-loss and target checks are working again. You do not need to do anything.",
            "error",
        )


def _ask_the_owner(db: Session, order: Order) -> None:
    """The saved message is also the mark that the owner has been told."""
    told = "The owner was asked to check this sale: a restart cut it off half way."
    if order.status_message == told or not _still_open(db, order):
        return
    if not execution._may_attempt(("unfinished_sale", order.id)):
        return
    delivered = execution.notifier.send_sync(
        f"⚠️ <b>Please check a sale in Zerodha · {_symbol(db, order)}</b>\n"
        f"A restart cut off the sale of {order.quantity:,} shares, and the app cannot tell if Zerodha got "
        "the order. It will not sell them again by itself, so <b>the stop-loss is not working for this "
        "stock</b>.\nLook at today's orders in the Kite app. If the shares were sold, use “Record sale” in "
        "TradeMind. If not, sell them in Kite when you want to, then record it.",
        "error",
    )
    if execution._alert_settled(db, delivered, "error"):
        order.status_message = told
        execution._ALERT_ATTEMPTS.pop(("unfinished_sale", order.id), None)
    log.warning("unfinished_sales.owner_asked", order_id=order.id, delivered=delivered)


def _still_open(db: Session, order: Order) -> bool:
    status = db.scalar(select(Position.status).where(Position.id == order.position_id))
    return status == PositionStatus.OPEN


def _symbol(db: Session, order: Order) -> str:
    return (
        db.scalar(select(Instrument.tradingsymbol).where(Instrument.id == order.instrument_id)) or "a stock"
    )
