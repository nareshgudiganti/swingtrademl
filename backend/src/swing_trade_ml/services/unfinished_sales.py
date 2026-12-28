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
minute. So that it cannot hold the check up, a sale whose rows are locked is left for the next run, and the
messages are handed back, to be sent after the check. It never places an order. Only orders older than
EXIT_CLAIM_TTL are touched, because a younger one may still be busy in another process; a slower one finds out
in close_position that its order was settled here.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from swing_trade_ml.brokers.base import OrderResult
from swing_trade_ml.core.enums import OrderStatus, PositionStatus, TradingMode, TransactionType
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Order, Position, Strategy
from swing_trade_ml.services import execution

log = get_logger(__name__)

#: The longest wait for any locked row: the stop-loss check of every stock comes after this.
LOCK_WAIT = "200ms"

#: Sends one message. Called with a session, after the stop-loss check.
Message = Callable[[Session], None]


def finish(db: Session) -> list[Message]:
    """Settle every sale that was cut off. One that fails is logged and does not stop the others.
    Returns the messages about them, for `tell`."""
    messages: list[Message] = []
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
            _settle(db, order_id, messages)
        except Exception:
            log.exception("unfinished_sales.failed", order_id=order_id)
            db.rollback()
    return messages


def tell(db: Session, messages: list[Message]) -> None:
    for send in messages:
        try:
            send(db)
        except Exception:
            log.exception("unfinished_sales.message_failed")
            db.rollback()


def _wait_briefly(db: Session) -> None:
    """Until the next commit, a locked row is an error after LOCK_WAIT."""
    db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'"))


def _settle(db: Session, order_id: int, messages: list[Message]) -> None:
    order = db.get(Order, order_id)
    _wait_briefly(db)
    db.refresh(order, with_for_update=True)  # its seller may have finished it since it was listed
    if order.status == OrderStatus.COMPLETE and order.filled_at is None and order.average_price:
        _book(db, order, messages)
    elif (
        order.status == OrderStatus.PENDING and not order.broker_order_id and order.mode == TradingMode.PAPER
    ):
        _give_up(db, order)
        messages.append(partial(_tell_gave_up, order_id=order.id))
    elif order.filled_at is None and order.status in (OrderStatus.PENDING, OrderStatus.COMPLETE):
        messages.append(partial(_ask_the_owner, order_id=order.id))
    db.commit()


def _book(db: Session, order: Order, messages: list[Message]) -> None:
    """Close the position, or the part sold, as the sale itself would have, with the usual message."""

    def later(message: str, event: str) -> None:
        messages.append(lambda _db: execution.notifier.send_sync(message, event))

    order.filled_at = order.placed_at  # the time close_position gives the trade
    result = OrderResult(
        broker_order_id=order.broker_order_id or "",
        status=OrderStatus.COMPLETE,
        filled_quantity=order.filled_quantity or order.quantity,
        average_price=order.average_price,
        brokerage=order.brokerage,
        taxes=order.taxes,
    )
    execution._finish_reconciled_order(db, order, result, send_sale=later)
    log.warning("unfinished_sales.booked", order_id=order.id, position_id=order.position_id)


def _give_up(db: Session, order: Order) -> None:
    order.status = OrderStatus.REJECTED
    order.status_message = "Not filled: this practice sale was cut off half way by a restart."
    db.commit()
    log.warning("unfinished_sales.gave_up", order_id=order.id, position_id=order.position_id)


def _tell_gave_up(db: Session, order_id: int) -> None:
    order = db.get(Order, order_id)
    if not _still_open(db, order):
        return  # the check has sold the shares since, and has said so
    execution.notifier.send_sync(
        f"⚠️ <b>Practice sale did not finish · {_symbol(db, order)}</b>\n"
        f"A restart cut off the sale of {order.quantity:,} shares before anything was sold. The stop-loss "
        "and target checks of this stock are working again. You do not need to do anything.",
        "error",
    )


def _ask_the_owner(db: Session, order_id: int) -> None:
    """The saved message is also the mark that the owner has been told."""
    told = "The owner was asked to check this sale: a restart cut it off half way."
    order = db.get(Order, order_id)
    db.refresh(order)
    if order.filled_at is not None or (order.broker_order_id and order.status != OrderStatus.COMPLETE):
        return  # its seller was only slow, and has the broker's answer by now
    if order.status_message == told or not _still_open(db, order):
        return
    if not execution._may_attempt(("unfinished_sale", order.id)):
        return
    delivered = execution.notifier.send_sync(_check_zerodha_message(db, order), "error")
    if execution._alert_settled(db, delivered, "error"):
        _wait_briefly(db)
        order.status_message = told
        db.commit()
        execution._ALERT_ATTEMPTS.pop(("unfinished_sale", order.id), None)
    log.warning("unfinished_sales.owner_asked", order_id=order.id, delivered=delivered)


def _check_zerodha_message(db: Session, order: Order) -> str:
    """The first order may still be waiting at Zerodha, so nothing here may lead to a second sale."""
    strategy = db.scalar(select(Strategy.name).where(Strategy.id == order.strategy_id))
    if strategy == execution.REAL_TRADING_STRATEGY_NAME:
        protection = (
            "The app never sells My Holdings by itself. Your stop-loss alert for this stock still works."
        )
        if_sold = "press “I sold this” in My Holdings."
        then = ", then press “I sold this” in My Holdings"
    else:
        protection = (
            "It will not sell them again by itself, so <b>the stop-loss is not working for this stock</b>."
        )
        if_sold = "TradeMind still shows them as held until the sale is recorded."
        then = ""
    placed = order.placed_at.astimezone(execution._IST)
    return (
        f"⚠️ <b>Please check a sale in Zerodha · {_symbol(db, order)}</b>\n"
        f"A restart cut off the sale of {order.quantity:,} shares on {placed.day} {placed:%b}, and the app "
        f"cannot tell if Zerodha got the order. {protection}\n"
        "First look for that sell order in the Kite app, and check if you still hold the shares there.\n"
        "• The order is still waiting: do not sell again. Wait until it is done, or cancel it first.\n"
        f"• The shares were sold: {if_sold}\n"
        "• You still hold the shares, and there is no such order or it was cancelled or rejected: nothing "
        f"was sold. You can sell them in Kite if you want to{then}."
    )


def _still_open(db: Session, order: Order) -> bool:
    status = db.scalar(select(Position.status).where(Position.id == order.position_id))
    return status == PositionStatus.OPEN


def _symbol(db: Session, order: Order) -> str:
    return (
        db.scalar(select(Instrument.tradingsymbol).where(Instrument.id == order.instrument_id)) or "a stock"
    )
