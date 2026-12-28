"""Execution: turning signals into orders, positions and trades.

This is the only module that writes Order/Position/Trade rows. Strategies decide
*what*, risk decides *how much*, and this decides *whether and when* — keeping
those three concerns separate is what makes the paper phase's results
attributable to the strategy rather than to the plumbing.
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from swing_trade_ml.brokers import OrderRequest, OrderResult, get_broker
from swing_trade_ml.brokers.base import REAL_HOLDINGS_TAG_PREFIX
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.strategy_policy import (
    exits_are_advisory,
    is_advisory,
    is_staged,
    require_broker_execution,
)
from swing_trade_ml.core.enums import (
    ExitReason,
    OrderStatus,
    OrderType,
    PositionStatus,
    ProductType,
    SignalType,
    TradingMode,
    TransactionType,
)
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import last_closed_trading_day
from swing_trade_ml.db.models.market import Instrument
from swing_trade_ml.db.models.trading import Order, Position, Signal, Strategy, Trade
from swing_trade_ml.ml import real_question
from swing_trade_ml.notifications import alert_policy, notifier
from swing_trade_ml.services import (
    alert_settings,
    position_policy,
    risk,
    score_history,
    sell_labels,
    system_state,
)
from swing_trade_ml.services.costs import compute_charges
from swing_trade_ml.services.entry_lock import EntryLockBusy, entry_lock
from swing_trade_ml.services.exit_policy import (
    exit_confidence_for,
    exit_policy_for_strategy,
    scale_out_quantity,
)
from swing_trade_ml.services.portfolio import (
    REAL_TRADING_STRATEGY_NAME,
    portfolio_value_and_cash,
    record_price,
)

log = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


def make_signal_key(strategy: Strategy, instrument: Instrument, decision, mode: str, now: datetime) -> str:
    """One scan decision = one key (#360): strategy, stock, mode, type, horizon and trading session.

    The session is the last closed trading day of the scan time, so a retry after midnight still maps to the
    session it belongs to."""
    kind = getattr(decision.signal, "value", decision.signal)
    horizon = decision.horizon_days if decision.horizon_days is not None else "-"
    session = last_closed_trading_day(now).isoformat()
    return f"{strategy.id}:{instrument.id}:{mode}:{kind}:{horizon}:{session}"


def _signal_by_key(db: Session, key: str) -> Signal | None:
    return db.execute(select(Signal).where(Signal.signal_key == key)).scalars().first()


# A rejection that says "not now", not "no": the entry lock was busy, or the idea was ranked out of the slots.
# Such a signal stays retryable in the same session (the retry goes through the full risk check again).
RETRYABLE_KEY = "retryable_rejection"


def _mark_retryable(signal: Signal) -> None:
    signal.features = {**(signal.features or {}), RETRYABLE_KEY: True}


def _is_retryable(signal: Signal) -> bool:
    return bool((signal.features or {}).get(RETRYABLE_KEY)) and not signal.was_executed


def _clear_retryable(db: Session, signal: Signal) -> None:
    """A retry starts clean: the "not now" reason (and a practice-brain SLOTS tag it caused) is removed."""
    features = dict(signal.features or {})
    features.pop(RETRYABLE_KEY, None)
    if features.get("blocked_by_risk_limit") == "SLOTS":
        features.pop("blocked_by_risk_limit", None)
    signal.features = features
    signal.rejection_reason = None
    db.commit()


def _is_settled(signal: Signal) -> bool:
    """A signal that already has its FINAL outcome: executed, advisory, a risk-check block or position-already-open
    (a rejection_reason without the retryable mark). Nothing is left for a retry to do."""
    return (
        signal.signal_type == SignalType.HOLD
        or signal.was_executed
        or signal.advisory_only
        or (signal.rejection_reason is not None and not _is_retryable(signal))
    )


def _has_order(db: Session, signal_id: int | None) -> bool:
    """True when ANY order (any status) was ever written for this signal. A retry must never place another:
    the existing one may be PENDING, filled but not yet booked, or half-written; reconciliation settles it."""
    if signal_id is None:
        return False
    return db.execute(select(Order.id).where(Order.signal_id == signal_id).limit(1)).first() is not None


def record_signal(
    db: Session,
    strategy: Strategy,
    instrument: Instrument,
    decision,
    mode: str,
    quantity: int | None = None,
) -> Signal:
    now = _now()
    key = make_signal_key(strategy, instrument, decision, mode, now)
    existing = _signal_by_key(db, key)
    if existing is not None:
        if quantity is not None and existing.suggested_quantity is None:
            existing.suggested_quantity = quantity  # an unfinished row being completed by the retry
        return existing  # a retried scan: the same decision is never recorded twice
    signal = Signal(
        signal_key=key,
        strategy_id=strategy.id,
        instrument_id=instrument.id,
        signal_type=decision.signal,
        mode=mode,
        price=decision.price,
        confidence=decision.confidence,
        suggested_quantity=quantity,
        stop_loss=decision.stop_loss,
        take_profit=decision.take_profit,
        horizon_days=decision.horizon_days,
        reason=decision.reason,
        features=decision.features,
        generated_at=now,
    )
    try:
        with db.begin_nested():
            db.add(signal)
    except IntegrityError:
        # A concurrent scan wrote the same key between the look-up and the insert: use its row.
        existing = _signal_by_key(db, key)
        if existing is None:
            raise
        db.commit()
        return existing
    db.commit()
    db.refresh(signal)
    return signal


def _finalize_open_position(
    db: Session,
    strategy: Strategy,
    instrument: Instrument,
    mode: str,
    quantity: int,
    fill_price: float,
    brokerage: float,
    taxes: float,
    stop_loss: float | None,
    take_profit: float | None,
    entry_at: datetime,
    entry_confidence: float | None = None,
    signal: Signal | None = None,
) -> Position:
    """Shared by the broker-filled path and the manual (self-reported) path —
    both end up with the same fill_price/brokerage/taxes, just sourced
    differently.

    Buying a stock this strategy already holds does NOT add a row: the open
    position grows and its entry price becomes the weighted average. Cash
    (entry_price * quantity + total_charges) stays exact because
    avg * total_qty equals the sum of what each buy cost."""
    existing = db.execute(
        select(Position)
        .where(
            Position.mode == mode,
            Position.instrument_id == instrument.id,
            Position.strategy_id == strategy.id,
            Position.status == PositionStatus.OPEN,
        )
        .order_by(Position.entry_at)
    ).scalars().first()
    if existing is not None:
        old_qty = existing.quantity
        new_qty = old_qty + quantity
        existing.entry_price = (existing.entry_price * old_qty + fill_price * quantity) / new_qty
        existing.quantity = new_qty
        existing.initial_quantity = (existing.initial_quantity or old_qty) + quantity
        existing.total_charges = (existing.total_charges or 0.0) + brokerage + taxes
        existing.highest_price = max(existing.highest_price or fill_price, fill_price)
        existing.current_price = fill_price
        # Keep the existing stop/target and the original entry date: an add
        # never loosens protection or restarts the time-stop clock. Only fill
        # them in if the position had none.
        if existing.stop_loss is None:
            existing.stop_loss = stop_loss
            existing.initial_stop_loss = stop_loss
        if existing.take_profit is None:
            existing.take_profit = take_profit
        db.commit()
        db.refresh(existing)
        return existing

    position = Position(
        strategy_id=strategy.id,
        instrument_id=instrument.id,
        mode=mode,
        status=PositionStatus.OPEN,
        quantity=quantity,
        initial_quantity=quantity,
        entry_price=fill_price,
        entry_at=entry_at,
        stop_loss=stop_loss,
        initial_stop_loss=stop_loss,
        take_profit=take_profit,
        highest_price=fill_price,
        current_price=fill_price,
        total_charges=brokerage + taxes,
        entry_confidence=entry_confidence,
        last_confidence=entry_confidence,
    )
    db.add(position)
    # #697 L5: remember what opened it, in the same commit. Record only; it can never fail the entry.
    position_policy.record(db, position, strategy, instrument, signal)
    db.commit()
    db.refresh(position)
    return position


def open_position(
    db: Session,
    strategy: Strategy,
    instrument: Instrument,
    signal: Signal,
    quantity: int,
) -> Position | None:
    """Place the entry order and, if it fills, create the position.

    The Order row is written before submission so a crash mid-flight leaves a
    record to reconcile against rather than an untracked broker order.
    """
    require_broker_execution(strategy)
    if _has_order(db, signal.id):
        log.warning("execution.entry.order_exists", symbol=instrument.tradingsymbol, signal_id=signal.id)
        return None  # an order for this signal already exists: never a second one (#360)
    broker = get_broker()
    now = datetime.now(UTC)

    order = Order(
        signal_id=signal.id,
        strategy_id=strategy.id,
        instrument_id=instrument.id,
        mode=broker.mode,
        transaction_type=TransactionType.BUY,
        order_type=OrderType.MARKET,
        # CNC, not MIS: a swing position is held overnight, and MIS would be
        # auto-squared-off by the broker at 15:20 the same day.
        product=ProductType.CNC,
        quantity=quantity,
        status=OrderStatus.PENDING,
        placed_at=now,
    )
    db.add(order)
    db.commit()
    db.refresh(order)

    request = OrderRequest(
        tradingsymbol=instrument.tradingsymbol,
        exchange=instrument.exchange,
        transaction_type=TransactionType.BUY,
        quantity=quantity,
        order_type=OrderType.MARKET,
        product=ProductType.CNC,
        tag=f"stml-{strategy.id}",
        own_funds=strategy.strategy_type == "tester_paper",
    )
    result = broker.place_order(request, db)

    order.broker_order_id = result.broker_order_id
    order.status = result.status
    order.filled_quantity = result.filled_quantity
    order.average_price = result.average_price
    order.brokerage = result.brokerage
    order.taxes = result.taxes
    order.slippage = result.slippage
    order.status_message = result.message
    if result.status == OrderStatus.COMPLETE:
        order.filled_at = now
    db.commit()

    if result.status != OrderStatus.COMPLETE:
        # Live orders legitimately return PENDING and are picked up later by
        # reconciliation; only the paper broker fills synchronously.
        log.info(
            "execution.entry.not_filled",
            symbol=instrument.tradingsymbol,
            status=result.status,
            message=result.message,
        )
        signal.rejection_reason = result.message
        db.commit()
        return None

    fill_price = result.average_price or signal.price
    position = _finalize_open_position(
        db,
        strategy,
        instrument,
        broker.mode,
        result.filled_quantity,
        fill_price,
        result.brokerage,
        result.taxes,
        signal.stop_loss,
        signal.take_profit,
        now,
        signal.confidence,
        signal=signal,
    )

    order.position_id = position.id
    signal.was_executed = True
    db.commit()

    log.info(
        "execution.entry.filled",
        symbol=instrument.tradingsymbol,
        qty=result.filled_quantity,
        price=fill_price,
        mode=broker.mode,
    )

    notifier.send_sync(
        _entry_message(instrument, position, signal, result, broker.mode),
        "fill",
        kind=_buy_alert_kind(broker.mode),
    )
    return position


def manual_open_position(
    db: Session,
    strategy: Strategy,
    instrument: Instrument,
    quantity: int,
    entry_price: float,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    brokerage: float | None = None,
    taxes: float | None = None,
    signal: Signal | None = None,
) -> Position:
    """Record a position the user filled themselves (e.g. an advisory-mode
    recommendation they acted on manually in Zerodha), rather than one this
    app placed through a broker.

    No Order row is created — there is no broker order to reconcile against.
    Charges default to the same paper cost-model estimate everything else
    uses (services/costs.py) when the caller doesn't supply their own.
    """
    now = datetime.now(UTC)

    if brokerage is None or taxes is None:
        default_brokerage, default_taxes = compute_charges(entry_price * quantity, TransactionType.BUY)
        brokerage = default_brokerage if brokerage is None else brokerage
        taxes = default_taxes if taxes is None else taxes

    # The strategy's own mode, not broker.mode — recording a real Zerodha
    # buy against a live-mode advisory strategy must tag it "live" even
    # while the broker itself is still in the paper phase, so it's tracked
    # (and shown) separately from paper-simulated positions rather than
    # silently collapsing into whichever mode the broker happens to be in.
    position = _finalize_open_position(
        db, strategy, instrument, strategy.mode, quantity, entry_price, brokerage, taxes,
        stop_loss, take_profit, now,
        signal.confidence if signal is not None else None,
        signal=signal,
    )

    if signal is not None:
        signal.was_executed = True
        db.commit()

    log.info(
        "execution.manual_entry.recorded",
        symbol=instrument.tradingsymbol,
        qty=quantity,
        price=entry_price,
        mode=strategy.mode,
    )

    notifier.send_sync(
        _manual_entry_message(instrument, position, strategy.mode),
        "fill",
        kind=_buy_alert_kind(strategy.mode),
    )
    return position


def _finalize_close_position(
    db: Session,
    position: Position,
    instrument: Instrument,
    fill_price: float,
    exit_brokerage: float,
    exit_taxes: float,
    reason: ExitReason,
    closed_at: datetime,
    note: str | None = None,
) -> Trade:
    """Sell every share still held and close the position.

    Shared by the broker-filled path and the manual (self-reported) path —
    both end up computing the same P&L off a fill_price/brokerage/taxes,
    just sourced differently.

    For a position that never scaled out this is exactly the original
    arithmetic. For one that did, `position.total_charges` already holds only
    the entry charges belonging to the shares still held (the sold slice took
    its share — see _finalize_partial_close), so this Trade row is charged
    the right amount without any extra apportioning here.
    """
    sold_quantity = position.quantity
    exit_charges = exit_brokerage + exit_taxes
    # This exit's charges: the remaining entry-side charges plus the exit's own.
    total_charges = position.total_charges + exit_charges

    gross_pnl = (fill_price - position.entry_price) * sold_quantity
    net_pnl = gross_pnl - total_charges
    # Return is measured against capital deployed, so charges are correctly
    # reflected as a drag on the actual investment.
    invested = position.entry_price * sold_quantity
    return_pct = net_pnl / invested if invested else 0.0
    holding_days = max(0, (closed_at - position.entry_at).days)

    had_partial_exit = (
        position.initial_quantity is not None and position.quantity < position.initial_quantity
    )
    earlier_realized = 0.0
    earlier_charges = 0.0
    if had_partial_exit:
        # The closed row reports the whole position — both exits — so the
        # Positions page and anything else reading a closed row sees the same
        # totals the Trade rows add up to.
        earlier_realized = position.realized_pnl or 0.0
        earlier_charges = float(
            db.execute(
                select(func.coalesce(func.sum(Trade.charges), 0.0)).where(
                    Trade.position_id == position.id
                )
            ).scalar_one()
        )

    position.status = PositionStatus.CLOSED
    position.exit_price = fill_price
    position.exit_at = closed_at
    position.exit_reason = reason
    position.realized_pnl = earlier_realized + net_pnl
    position.unrealized_pnl = 0.0
    position.current_price = fill_price
    position.total_charges = earlier_charges + total_charges
    if had_partial_exit:
        # Nothing is held any more; a closed row's quantity means the size of
        # the position, as it always has.
        position.quantity = position.initial_quantity
    if note:
        position.notes = note

    trade = Trade(
        position_id=position.id,
        strategy_id=position.strategy_id,
        instrument_id=instrument.id,
        mode=position.mode,
        symbol=instrument.tradingsymbol,
        quantity=sold_quantity,
        entry_price=position.entry_price,
        exit_price=fill_price,
        entry_at=position.entry_at,
        exit_at=closed_at,
        holding_days=holding_days,
        gross_pnl=gross_pnl,
        charges=total_charges,
        net_pnl=net_pnl,
        return_pct=return_pct,
        exit_reason=reason,
        is_win=net_pnl > 0,
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return trade


def _finalize_partial_close(
    db: Session,
    position: Position,
    instrument: Instrument,
    quantity: int,
    fill_price: float,
    exit_brokerage: float,
    exit_taxes: float,
    reason: ExitReason,
    closed_at: datetime,
    note: str | None = None,
) -> Trade:
    """Sell `quantity` of the shares held, write that slice's Trade, and keep
    the position OPEN with the rest.

    Charge apportionment is the part that silently corrupts P&L if it is
    wrong. The entry order's charges were paid once, for every share. The
    sold slice takes its pro-rata share of them (quantity / held) plus all of
    this exit's own charges; the remainder of the entry charges stays on the
    position for the shares still held. Charging the slice the FULL entry
    charges — what reusing _finalize_close_position would do — counts them
    twice once the rest is sold, and drifts paper cash by the same amount,
    because get_available_cash() treats `total_charges` on an open position
    as capital still locked in it.

    A SCALE_OUT also raises the stop to at least the entry price: the profit
    on the sold half is banked, and the half still held should no longer be
    able to become a loss. The trailing stop keeps ratcheting from there.
    """
    held = position.quantity
    if not 0 < quantity < held:
        raise ValueError(f"Partial exit of {quantity} from a position holding {held}")

    entry_charge_share = position.total_charges * quantity / held
    charges = entry_charge_share + exit_brokerage + exit_taxes

    gross_pnl = (fill_price - position.entry_price) * quantity
    net_pnl = gross_pnl - charges
    invested = position.entry_price * quantity
    return_pct = net_pnl / invested if invested else 0.0
    holding_days = max(0, (closed_at - position.entry_at).days)

    if position.initial_quantity is None:
        # A row from before partial exits existed that the backfill missed —
        # freeze its size now, before the first reduction loses it.
        position.initial_quantity = held
    position.quantity = held - quantity
    position.total_charges = position.total_charges - entry_charge_share
    position.realized_pnl = (position.realized_pnl or 0.0) + net_pnl
    mark = position.current_price or fill_price
    position.unrealized_pnl = (mark - position.entry_price) * position.quantity

    if reason == ExitReason.SCALE_OUT:
        position.scaled_out_at = closed_at
        if position.stop_loss is None or position.stop_loss < position.entry_price:
            position.stop_loss = position.entry_price
    if note:
        position.notes = note

    trade = Trade(
        position_id=position.id,
        strategy_id=position.strategy_id,
        instrument_id=instrument.id,
        mode=position.mode,
        symbol=instrument.tradingsymbol,
        quantity=quantity,
        entry_price=position.entry_price,
        exit_price=fill_price,
        entry_at=position.entry_at,
        exit_at=closed_at,
        holding_days=holding_days,
        gross_pnl=gross_pnl,
        charges=charges,
        net_pnl=net_pnl,
        return_pct=return_pct,
        exit_reason=reason,
        is_win=net_pnl > 0,
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return trade


def close_position(
    db: Session,
    position: Position,
    exit_price: float | None,
    reason: ExitReason,
    note: str | None = None,
    quantity: int | None = None,
    *,
    claimed: bool = False,
    by_owner: bool = False,
) -> Trade | None:
    """Exit a position (all of it, or `quantity` shares) and write the
    immutable Trade record for what was sold.

    Takes the sole right to sell first, and raises AlreadySelling when someone
    else has it or the position is closed (#1233). `claimed=True` is only for
    check_exits, which has already taken it. `by_owner`: see _claim_exit.

    `quantity` defaults to every share held, which is exactly the behaviour
    that existed before partial exits. A smaller quantity writes one Trade for
    that slice and leaves the position OPEN holding the rest; a quantity at or
    above what is held is simply a full close.
    """
    require_broker_execution(position.strategy)
    if quantity is not None and int(quantity) <= 0:
        raise ValueError(f"Cannot sell {quantity} shares of position {position.id}")
    with nullcontext() if claimed else _sole_seller(db, position, by_owner=by_owner):
        broker = get_broker()
        instrument = db.get(Instrument, position.instrument_id)
        if instrument is None:
            log.error("execution.exit.instrument_missing", position_id=position.id)
            return None

        held = position.quantity
        sell_quantity = held if quantity is None else min(int(quantity), held)
        if sell_quantity <= 0:
            raise ValueError(f"Cannot sell {quantity} shares of position {position.id}")

        now = datetime.now(UTC)

        order = Order(
            strategy_id=position.strategy_id,
            position_id=position.id,
            instrument_id=instrument.id,
            mode=broker.mode,
            transaction_type=TransactionType.SELL,
            order_type=OrderType.MARKET,
            product=ProductType.CNC,
            quantity=sell_quantity,
            status=OrderStatus.PENDING,
            # Stamped before submission: a live sell is finished by reconciliation
            # minutes later, which otherwise has no way back to this decision.
            exit_reason=reason,
            placed_at=now,
        )
        db.add(order)
        db.commit()

        request = OrderRequest(
            tradingsymbol=instrument.tradingsymbol,
            exchange=instrument.exchange,
            transaction_type=TransactionType.SELL,
            quantity=sell_quantity,
            order_type=OrderType.MARKET,
            product=ProductType.CNC,
            tag=f"stml-exit-{position.id}",
        )
        result = broker.place_order(request, db)

        # Held up for so long that services/unfinished_sales marked this practice order failed: it stays
        # failed, and the position's own checks have taken over (#1234).
        db.refresh(order, with_for_update=True)
        if order.status != OrderStatus.PENDING:
            db.commit()
            log.error("execution.exit.given_up_meanwhile", position_id=position.id, order_id=order.id)
            return None

        order.broker_order_id = result.broker_order_id
        order.status = result.status
        order.filled_quantity = result.filled_quantity
        order.average_price = result.average_price
        order.brokerage = result.brokerage
        order.taxes = result.taxes
        order.slippage = result.slippage
        order.status_message = result.message
        db.commit()

        if result.status != OrderStatus.COMPLETE:
            log.warning(
                "execution.exit.not_filled",
                symbol=instrument.tradingsymbol,
                status=result.status,
                message=result.message,
            )
            return None

        # The claim runs out after EXIT_CLAIM_TTL. If this sale was held up longer, the owner may have closed
        # the position meanwhile: it is then booked already and must not be booked again (#1233).
        if not _book_sale_lock(db, order, position):
            db.commit()
            log.error("execution.exit.booked_meanwhile", position_id=position.id, order_id=order.id)
            return None
        if position.status != PositionStatus.OPEN:
            order.status_message = "Not booked: the position was closed by hand while this sale was held up."
            if order.mode == TradingMode.PAPER:
                order.status = OrderStatus.CANCELLED
                order.filled_quantity = 0
            db.commit()
            log.error("execution.exit.closed_meanwhile", position_id=position.id, order_id=order.id)
            return None

        order.filled_at = now
        fill_price = result.average_price or exit_price or position.entry_price
        filled_quantity = result.filled_quantity or sell_quantity
        if filled_quantity < position.quantity:  # as just re-read: shares bought meanwhile were not sold
            trade = _finalize_partial_close(
                db, position, instrument, filled_quantity, fill_price,
                result.brokerage, result.taxes, reason, now, note,
            )
            log.info(
                "execution.partial_exit.filled",
                symbol=instrument.tradingsymbol,
                qty=filled_quantity,
                remaining=position.quantity,
                pnl=round(trade.net_pnl, 2),
                reason=reason,
            )
            notifier.send_sync(
                _partial_exit_message(instrument, trade, position, reason, broker.mode, _book(position)),
                "fill",
            )
            return trade

        trade = _finalize_close_position(
            db, position, instrument, fill_price, result.brokerage, result.taxes, reason, now, note
        )

        log.info(
            "execution.exit.filled",
            symbol=instrument.tradingsymbol,
            pnl=round(trade.net_pnl, 2),
            return_pct=round(trade.return_pct, 4),
            reason=reason,
        )

        notifier.send_sync(
            _exit_message(instrument, trade, reason, broker.mode, _book(position)),
            "fill",
        )
        return trade


def manual_close_position(
    db: Session,
    position: Position,
    exit_price: float,
    reason: ExitReason = ExitReason.MANUAL,
    brokerage: float | None = None,
    taxes: float | None = None,
) -> Trade:
    """Record the exit fill for a position the user closed themselves.

    Raises AlreadySelling when the position is closed or being sold (#1233):
    a sale recorded over one in progress would be booked twice.

    No Order row is created — there is no broker order to reconcile against.
    Charges default to the same paper cost-model estimate everything else
    uses (services/costs.py) when the caller doesn't supply their own.
    """
    instrument = db.get(Instrument, position.instrument_id)
    if instrument is None:
        raise ValueError(f"Instrument {position.instrument_id} not found for position {position.id}")
    _claim_or_refuse(db, position, by_owner=True, sells=False)

    # The claim does not stop reconciliation, which may be booking an earlier day's order right now. Like the
    # other two places that book a sale, this holds the position's row lock from this re-read until the commit
    # that writes the trade and closes the position. Nothing may commit in between (#1233).
    db.refresh(position, with_for_update=True)
    if position.status != PositionStatus.OPEN:
        db.commit()
        raise AlreadySelling("Position is already closed")

    if brokerage is None or taxes is None:
        default_brokerage, default_taxes = compute_charges(exit_price * position.quantity, TransactionType.SELL)
        brokerage = default_brokerage if brokerage is None else brokerage
        taxes = default_taxes if taxes is None else taxes

    now = datetime.now(UTC)
    position.exit_in_progress_at = None  # saved together with the close
    trade = _finalize_close_position(db, position, instrument, exit_price, brokerage, taxes, reason, now)

    log.info(
        "execution.manual_exit.recorded",
        symbol=instrument.tradingsymbol,
        pnl=round(trade.net_pnl, 2),
        return_pct=round(trade.return_pct, 4),
        reason=reason,
    )

    notifier.send_sync(
        _exit_message(instrument, trade, reason, position.mode, _book(position)), "fill"
    )
    return trade


# ------------------------------------------------- real My Holdings orders --

#: The settled per-trade rules (CLAUDE.md "Risk rules"): -4% stop, +8% target,
#: measured from the real fill of an app-placed My Holdings buy.
REAL_HOLDING_STOP_PCT = 0.04
REAL_HOLDING_TARGET_PCT = 0.08


def _place_real_holding_order(
    db: Session,
    *,
    strategy_id: int,
    instrument: Instrument,
    side: TransactionType,
    quantity: int,
    reference_price: float | None,
    position_id: int | None = None,
    exit_reason: ExitReason | None = None,
) -> Order:
    """Send one owner-placed My Holdings order to Zerodha.

    Always the Kite broker, never get_broker(): the bot is on paper, these are
    the owner's real shares. KiteBroker only lets it through while
    ALLOW_REAL_HOLDINGS_ORDERS is on, because of the reserved tag. Every check
    (limits, market clock, owned quantity) is done before this, in
    services/real_orders.py.

    `price` stores the price seen when the order was placed. It is a reference
    for the daily limit and the screen only — a MARKET order is sent without
    a price. Like every live order, the Position/Trade is finished later by
    reconcile_pending_orders once Zerodha reports the fill.
    """
    from swing_trade_ml.brokers.kite import kite_broker

    order = Order(
        strategy_id=strategy_id,
        position_id=position_id,
        instrument_id=instrument.id,
        mode=TradingMode.LIVE,
        transaction_type=side,
        order_type=OrderType.MARKET,
        product=ProductType.CNC,
        quantity=quantity,
        price=reference_price,
        status=OrderStatus.PENDING,
        exit_reason=exit_reason,
        placed_at=datetime.now(UTC),
    )
    db.add(order)
    db.commit()

    letter = "b" if side == TransactionType.BUY else "s"
    word = "BUY" if side == TransactionType.BUY else "SELL"
    try:
        result = kite_broker.place_order(
            OrderRequest(
                tradingsymbol=instrument.tradingsymbol,
                exchange=instrument.exchange,
                transaction_type=side,
                quantity=quantity,
                order_type=OrderType.MARKET,
                product=ProductType.CNC,
                tag=f"{REAL_HOLDINGS_TAG_PREFIX}{letter}{order.id}",
            ),
            db,
        )
    except Exception as exc:
        # place_order raises (not REJECTED) for a closed latch, a missing or
        # dead session and network trouble. Without this the row would stay
        # PENDING with no broker id, which reconciliation never looks at.
        if isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
            message = (
                "Zerodha did not answer, so we cannot tell if this order was placed. "
                "Check the Kite app before trying again."
            )
        else:
            message = f"Not sent to Zerodha: {exc}"
        order.status = OrderStatus.REJECTED
        order.status_message = message
        db.commit()
        notifier.send_sync(
            f"⚠️ <b>Real {word} refused · {instrument.tradingsymbol}</b>\n{message}",
            "error",
        )
        log.error(
            "execution.real_holding.send_failed",
            symbol=instrument.tradingsymbol, side=word, qty=quantity, error=str(exc),
        )
        raise
    order.broker_order_id = result.broker_order_id
    order.status = result.status
    order.status_message = result.message
    db.commit()

    if result.status == OrderStatus.REJECTED:
        notifier.send_sync(
            f"⚠️ <b>Real {word} refused by Zerodha · {instrument.tradingsymbol}</b>\n"
            f"{result.message or 'No reason given.'}",
            "error",
        )
    else:
        about = f" (about ₹{reference_price * quantity:,.0f})" if reference_price else ""
        notifier.send_sync(
            f"💰 <b>Real {word} sent · {instrument.tradingsymbol}</b>\n"
            f"{quantity:,} shares at market price{about}. Waiting for Zerodha to confirm.",
            "fill",
        )
    log.info(
        "execution.real_holding.sent",
        symbol=instrument.tradingsymbol, side=word, qty=quantity, status=str(result.status),
    )
    return order


def place_real_holding_buy(
    db: Session, strategy: Strategy, instrument: Instrument, quantity: int, reference_price: float
) -> Order:
    return _place_real_holding_order(
        db, strategy_id=strategy.id, instrument=instrument, side=TransactionType.BUY,
        quantity=quantity, reference_price=reference_price,
    )


def place_real_holding_sell(db: Session, position: Position, quantity: int) -> Order:
    instrument = db.get(Instrument, position.instrument_id)
    if instrument is None:
        raise ValueError(f"Instrument {position.instrument_id} not found for position {position.id}")
    return _place_real_holding_order(
        db, strategy_id=position.strategy_id, instrument=instrument, side=TransactionType.SELL,
        quantity=quantity, reference_price=position.current_price, position_id=position.id,
        exit_reason=ExitReason.MANUAL,
    )


def confidence_decay_status(
    entry_confidence: float | None,
    current_confidence: float,
    exit_confidence: float,
    already_alerted: bool,
    min_confidence: float | None = None,
    drop_threshold: float | None = None,
) -> str:
    """Pure decision: "alert" | "reset" | "none" — no DB, fully testable.

    Two conditions must BOTH hold before "alert": the drop from entry is at
    least drop_threshold, AND confidence has fallen into the "weakening"
    zone (the midpoint between min_confidence and exit_confidence). A single
    day's normal probability jitter right after a purchase (e.g. 66% -> 63%)
    must never trigger this on its own — only a real decline into genuinely
    weaker territory does.
    """
    min_confidence = real_question.min_confidence() if min_confidence is None else min_confidence
    drop_threshold = settings.CONFIDENCE_DECAY_ALERT_PCT if drop_threshold is None else drop_threshold

    if entry_confidence is None:
        return "none"

    warning_zone = (min_confidence + exit_confidence) / 2
    in_weak_zone = current_confidence < warning_zone
    drop = entry_confidence - current_confidence

    if in_weak_zone and drop >= drop_threshold:
        return "none" if already_alerted else "alert"
    if not in_weak_zone and already_alerted:
        return "reset"
    return "none"


def _check_confidence_decay(
    db: Session, position: Position, strategy: Strategy, instrument: Instrument,
    current_confidence: float | None, mode: str,
) -> None:
    """Warn once when a held position's confidence has genuinely declined.

    Neither the stop-loss nor the target reacts to the thesis itself
    weakening, only to price — this is the early warning for that gap.
    """
    if current_confidence is None:
        return
    position.last_confidence = current_confidence

    exit_confidence = exit_confidence_for(strategy)
    status = confidence_decay_status(
        position.entry_confidence,
        current_confidence,
        exit_confidence,
        already_alerted=position.confidence_alert_sent_at is not None,
    )

    # Keep the day's score for the trail, and learn whether it just slipped
    # into a worse band (strong -> easing -> weak) versus the last day on file.
    recorded = score_history.record_score(
        db,
        position.id,
        current_confidence,
        exit_confidence,
        model_version=(strategy.params or {}).get("model_name"),
        entry_score=position.entry_confidence,
    )

    if status == "alert":
        if _may_attempt(("confidence", position.id)):
            delivered = notifier.send_sync(
                _confidence_decay_message(instrument, position, current_confidence, position.mode or mode),
                "signal",
                kind=alert_policy.HOLDING_WARNINGS,
            )
            # Marked sent only once the message is settled (#480): a failed send is tried again after the
            # retry gap. The app derives the weakening state from the score, so a failure hides nothing.
            if _alert_settled(db, delivered, "signal", alert_policy.HOLDING_WARNINGS):
                position.confidence_alert_sent_at = datetime.now(UTC)
                _ALERT_ATTEMPTS.pop(("confidence", position.id), None)
                # This message already covers the band change; one per day is enough.
                score_history.mark_alerted(db, position.id)
        db.commit()
        return
    if status == "reset":
        position.confidence_alert_sent_at = None

    send_band_alert = recorded.worsened and not recorded.already_alerted
    if send_band_alert:
        score_history.mark_alerted(db, position.id)
    db.commit()
    if send_band_alert:
        notifier.send_sync(
            _score_band_message(
                instrument, position, current_confidence, recorded.band, position.mode or mode
            ),
            "signal",
            kind=alert_policy.HOLDING_WARNINGS,
        )


# Smaller than settings.CONFIDENCE_DECAY_ALERT_PCT (0.15) on purpose: this is
# a cosmetic "starting to ease" cue for the Positions page, not a trading
# decision or a notification trigger, so it's fine for it to catch smaller
# moves than the real alert does. 0.66 -> 0.63 (0.03) still reads as "hold" —
# consistent with confidence_decay_status() never firing on that jitter.
EARLY_DIP_DROP_PCT = 0.05


def exit_reason_for(position: Position, price: float, policy, now: datetime) -> ExitReason | None:
    """Pure: the full-exit reason a position has reached at `price`, or None: its stop, its target, then
    the time limit. The one rule check_exits acts on and the app reads, so a screen never disagrees
    with a sweep."""
    if position.stop_loss and price <= position.stop_loss:
        return ExitReason.STOP_LOSS_HIT
    if position.take_profit and price >= position.take_profit:
        return ExitReason.TARGET_HIT
    if (now - position.entry_at).days >= policy.time_stop_days:
        # Capital tied up this long in a swing trade is a failed thesis,
        # regardless of whether it is slightly up or down.
        return ExitReason.TIME_STOP
    return None


def exit_alert_due(position: Position, broker_mode: str, now: datetime | None = None) -> bool:
    """True when the sweep would warn about this position (advisory, or in the other book) because it is
    at its stop, target or time limit. The app shows "exit" from this as well as from the delivered flag,
    so a Telegram outage never hides an exit (#480)."""
    strategy = position.strategy
    if position.current_price is None or not (exits_are_advisory(strategy) or position.mode != broker_mode):
        return False
    policy = exit_policy_for_strategy(strategy)
    return exit_reason_for(position, position.current_price, policy, now or datetime.now(UTC)) is not None


def position_action(
    entry_confidence: float | None,
    last_confidence: float | None,
    alert_sent: bool,
    holding_days: int,
    horizon_days: int | None,
    exit_confidence: float,
    exit_signal_pending: bool = False,
    min_confidence: float | None = None,
    exit_alert_sent: bool = False,
) -> tuple[str, str]:
    """Pure: the single "what should I do" read for one open position —
    what the Positions page shows instead of making the user cross-reference
    the Day column, the Confidence column, and a signal on a different page.

    Leads with the model's CURRENT, freshly re-evaluated confidence — not a
    fact about elapsed time. The model has no memory of its own earlier call;
    every day it re-asks "what's the probability of a move from here", so
    "day 5 of 5 and still red" is not itself informative — what matters is
    whether today's confidence still leans bullish, is fading toward the
    exit floor, or has already crossed it. Day count and any horizon-elapsed
    note are folded in as supporting detail, not the headline.

    Priority, strongest first: an exit alert already sent because the position
    reached its stop, target or time limit — a fact about price, so it beats
    any view the model currently holds — then a real EXIT signal the strategy
    hasn't acted on (advisory mode only — an "auto" strategy closes
    automatically, so a still-open position can never actually have one), then
    an already-sent confidence-decay alert, then the fresh directional read.

    `exit_alert_sent` exists because a position can be past its stop while the
    model still reads bullish, and before this was wired in that position came
    back as "Still bullish — model would buy this fresh right now" even though
    the app had already messaged the owner telling them to sell it. Only
    advisory positions can reach that state: an automatic strategy closes at
    its stop rather than alerting.
    """
    min_confidence = real_question.min_confidence() if min_confidence is None else min_confidence

    if exit_alert_sent:
        return "exit", "Sell alert already sent — it reached its exit level and is still open"

    if exit_signal_pending:
        return "exit", "Exit signal — model wants out, not yet closed"

    horizon_note = ""
    if horizon_days is not None and holding_days >= horizon_days:
        horizon_note = f" (original {horizon_days}-day call has passed, day {holding_days})"

    if alert_sent:
        conf = f"{last_confidence:.0%}" if last_confidence is not None else "?"
        return "alert", f"Losing conviction ({conf} today) — alert already sent{horizon_note}"

    if last_confidence is None:
        detail = (
            f"day {holding_days} of {horizon_days}" if horizon_days is not None else f"day {holding_days}"
        )
        return "hold", f"Hold — {detail}, no fresh confidence reading yet"

    if last_confidence >= min_confidence:
        return (
            "bullish",
            f"Still bullish ({last_confidence:.0%} today) — model would buy this fresh right now"
            f"{horizon_note}",
        )

    warning_zone = (min_confidence + exit_confidence) / 2
    if last_confidence < warning_zone:
        return (
            "weak",
            f"Losing conviction ({last_confidence:.0%} today) — approaching exit level{horizon_note}",
        )

    if (
        entry_confidence is not None
        and entry_confidence - last_confidence >= EARLY_DIP_DROP_PCT
    ):
        return (
            "dip",
            f"Confidence easing ({entry_confidence:.0%} → {last_confidence:.0%}) today — "
            f"below the buy bar but not weak yet{horizon_note}",
        )

    return "hold", f"Neutral ({last_confidence:.0%} today) — below buy bar, holding steady{horizon_note}"


def _is_practice_brain(db: Session, strategy: Strategy) -> bool:
    """A staged (brain) strategy while the owner's stage is practice (shadow):
    its refused ideas are not risk events — nothing could have been bought —
    so they stay off /safety/risk-events; the signal still records why."""
    if not is_staged(strategy):
        return False
    # Imported here: brain_golive.approvals imports this module.
    from swing_trade_ml.services.brain_golive.stage import current_stage

    stage_now = current_stage(db)
    return not (stage_now == "approval" or stage_now == "auto")


BLOCKED_BY_RISK_KEY = "blocked_by_risk_limit"
BLOCKED_BY_RISK_PREFIX = "Blocked by a risk limit (practice evidence only)"


def _mark_blocked_by_risk(signal: Signal, rule: str | None, reason: str | None) -> None:
    """Label a practice-brain idea that version 1's risk limits refused.

    The idea is still scored to its outcome (it has stop/target) but is tagged
    so it is counted separately from ideas that could really have been placed
    (services/brain_golive/compare.py). Only called for the practice brain;
    nothing here loosens a limit or changes an order path.
    """
    signal.features = {**(signal.features or {}), BLOCKED_BY_RISK_KEY: rule or "OTHER"}
    signal.rejection_reason = f"{BLOCKED_BY_RISK_PREFIX}: {reason}" if reason else BLOCKED_BY_RISK_PREFIX


# tv22 / fx2 (owner approved C on 2026-10-25): in practice stage the brain has one reserved slot, so at
# most one idea a day counts toward the 30 — the highest-ranked TRADE that passes every risk check (the
# scan tries BUYs strongest first) — and a stock that is already a counted, unfinished idea does not count
# again. The rest are still recorded and scored, tagged with this key, and reported apart
# (services/brain_golive/compare.py). Never counted toward the gate.
BEYOND_SLOT_KEY = "beyond_reserved_slot"
_IST = ZoneInfo("Asia/Kolkata")
BEYOND_SLOT_PREFIX = "Beyond the brain's one reserved slot (practice evidence only)"


def _counted_brain_ideas(db: Session, strategy: Strategy, exclude_id: int) -> list[Signal]:
    """This strategy's practice BUY ideas that count toward the gate (no tag, not refused)."""
    rows = db.execute(
        select(Signal).where(
            Signal.strategy_id == strategy.id,
            Signal.signal_type == SignalType.BUY,
            Signal.rejection_reason.is_(None),
            Signal.id != exclude_id,
        )
    ).scalars()
    return [
        s
        for s in rows
        if not (s.features or {}).get(BLOCKED_BY_RISK_KEY) and not (s.features or {}).get(BEYOND_SLOT_KEY)
    ]


def _beyond_reserved_slot(db: Session, strategy: Strategy, signal: Signal) -> str | None:
    """Why this passing practice idea does not take the brain's one counted slot, or None if it does."""
    today = signal.generated_at.astimezone(_IST).date()
    counted = _counted_brain_ideas(db, strategy, signal.id)
    todays = [s for s in counted if s.generated_at.astimezone(_IST).date() == today]
    if any(s.instrument_id == signal.instrument_id for s in todays):
        return None  # the same idea recorded again today: one_per_day keeps one of them
    if todays:
        return "ONE_PER_DAY"
    if any(s.instrument_id == signal.instrument_id and s.outcome is None for s in counted):
        return "ALREADY_COUNTED"
    return None


def _mark_beyond_slot(signal: Signal, why: str) -> None:
    signal.features = {**(signal.features or {}), BEYOND_SLOT_KEY: why}
    detail = (
        "a stronger idea already took today's counted slot"
        if why == "ONE_PER_DAY"
        else "this stock is already a counted idea that has not finished"
    )
    signal.rejection_reason = f"{BEYOND_SLOT_PREFIX}: {detail}"


def _refresh_confidence(db: Session, strategy: Strategy, instrument: Instrument, decision, mode: str) -> None:
    """The read-only part of a scan that must still run on a same-session rescan: the model's freshest read on a
    stock already held (the same logic as the main path of process_decision)."""
    if is_staged(strategy):
        return
    positions = db.execute(
        select(Position).where(
            Position.mode == mode,
            Position.strategy_id == strategy.id,
            Position.instrument_id == instrument.id,
            Position.status == PositionStatus.OPEN,
        )
    ).scalars().all()
    confidence = decision.confidence
    if decision.signal in (SignalType.EXIT, SignalType.SELL) and confidence is not None:
        confidence = round(1.0 - confidence, 3)
    for position in positions:
        _check_confidence_decay(db, position, strategy, instrument, confidence, mode)


def process_decision(
    db: Session,
    strategy: Strategy,
    instrument: Instrument,
    decision,
    *,
    ranked_out_reason: str | None = None,
) -> Signal | None:
    """Route one strategy decision through risk checks to execution.

    Always records the signal — including rejected ones, with the reason —
    because a strategy's rejected entries are as much a part of its track record
    as its filled ones.

    `ranked_out_reason` is set by the scan loop (engine.run_strategy /
    backtest.run_backtest) when this BUY lost out to higher-confidence
    candidates from the same scan — see services/risk.rank_buy_candidates().
    Short-circuits straight to a rejected signal, skipping the risk/position
    queries below entirely since this candidate was never going to be acted
    on regardless of what they'd say.
    """
    broker = get_broker()
    # The strategy's own mode, not necessarily broker.mode: an advisory
    # strategy tracking real trades is scanned regardless of the broker's
    # current paper/live mode (see engine.run_all_active), and every bit of
    # its bookkeeping below — existing positions, exposure, signals — must
    # stay scoped to that strategy's own mode rather than whatever the
    # broker happens to be running right now.
    mode = strategy.mode

    # A retried scan (#360): a decision already settled for this session is returned as it is, with no second
    # risk check, order, alert or risk event. One that was written but never finished (no order, no rejection)
    # falls through, and record_signal hands back that same row so the retry completes it exactly once.
    prior = _signal_by_key(db, make_signal_key(strategy, instrument, decision, mode, _now()))
    announce = True  # False when an earlier attempt already got as far as the entry alert
    if prior is not None and (_is_settled(prior) or _has_order(db, prior.id)):
        _refresh_confidence(db, strategy, instrument, decision, mode)
        return prior
    if prior is not None:
        if _is_retryable(prior):
            _clear_retryable(db, prior)
        else:
            announce = False

    if decision.signal == SignalType.BUY and ranked_out_reason:
        signal = record_signal(db, strategy, instrument, decision, mode)
        signal.rejection_reason = ranked_out_reason
        _mark_retryable(signal)
        if _is_practice_brain(db, strategy):
            _mark_blocked_by_risk(signal, "SLOTS", ranked_out_reason)
        db.commit()
        return signal

    # Scoped by strategy, not just mode+instrument: each strategy manages its
    # own book independently (the SMA-crossover benchmark and ml_swing can
    # both hold the same symbol at once — that's the point of running them
    # side by side). Pyramiding also means this can legitimately be more than
    # one row, so it's a list, not a single scalar.
    existing_positions = list(
        db.execute(
            select(Position).where(
                Position.mode == mode,
                Position.strategy_id == strategy.id,
                Position.instrument_id == instrument.id,
                Position.status == PositionStatus.OPEN,
            )
        )
        .scalars()
        .all()
    )

    # Track the model's freshest read on anything already held, regardless of
    # what today's decision turns out to be — a currently-open position can
    # just as easily re-trigger BUY (rejected below as a duplicate) or EXIT
    # as it can HOLD, and the Positions page's "what does the model think
    # right now" read must not go stale just because today's verdict wasn't
    # literally HOLD. (Previously scoped to the HOLD branch only, which is
    # exactly why a position the model was newly bullish enough on to BUY
    # again showed a stale "no reading yet" instead of that fresh number.)
    # SignalDecision.confidence is conviction *in the decision*, and on an EXIT
    # ml_swing sets it to `1 - probability` — conviction in getting out. Stored
    # raw, that inverts the meaning of last_confidence exactly where it matters
    # most: a stock the model rates 25% shows as 0.75, the highest number on
    # the page, while the badge says Exit. It also silently disabled the decay
    # alert, since confidence_decay_status compares this value against the weak
    # zone and an inverted 0.75 never looks weak.
    #
    # Positions want the model's read on *the stock*, so undo the inversion.
    bullish_confidence = decision.confidence
    if (
        decision.signal in (SignalType.EXIT, SignalType.SELL)
        and bullish_confidence is not None
    ):
        bullish_confidence = round(1.0 - bullish_confidence, 3)

    # Not for a staged (brain) strategy: its confidence is not always a
    # probability (BrainDecision.score_source), so the decay alert would
    # misread it — strategies/brain.py strips it from HOLDs for the same reason.
    if not is_staged(strategy):
        for position in existing_positions:
            _check_confidence_decay(db, position, strategy, instrument, bullish_confidence, mode)

    if decision.signal == SignalType.HOLD:
        return record_signal(db, strategy, instrument, decision, mode)

    if decision.signal in (SignalType.EXIT, SignalType.SELL):
        signal = record_signal(db, strategy, instrument, decision, mode)
        if not existing_positions:
            signal.rejection_reason = "No open position to exit"
            db.commit()
            return signal
        # exits_are_advisory, not is_advisory: a staged (brain) row's positions
        # exist only because the owner approved the order, so they are sold here.
        if exits_are_advisory(strategy):
            signal.advisory_only = True
            db.commit()
            for position in existing_positions:
                notifier.send_sync(
                    _advisory_exit_message(instrument, position, decision.reason, mode), "signal"
                )
            return signal
        if mode != broker.mode:
            # Only a staged row gets here (the scan refuses an auto row whose
            # mode differs from the broker's). Selling now would go through
            # the other book's broker, so the owner is told instead.
            signal.advisory_only = True
            db.commit()
            for position in existing_positions:
                notifier.send_sync(
                    _advisory_exit_message(
                        instrument, position, decision.reason, mode,
                        note=_other_book_note(position.mode, broker.mode),
                    ),
                    "signal",
                )
            return signal
        # An EXIT decision is strategy-level ("get out of this name"), so
        # every open tranche closes together, not just the first one found.
        executed = skipped = False
        for position in existing_positions:
            try:
                trade = close_position(db, position, decision.price, ExitReason.SIGNAL_EXIT, decision.reason)
            except AlreadySelling as exc:
                log.info("execution.signal_exit.skipped", position_id=position.id, reason=str(exc))
                skipped = True
                continue
            executed = executed or trade is not None
        # A skipped one may keep shares (a half-sale), so the signal stays open for the next scan.
        signal.was_executed = executed and not skipped
        db.commit()
        return signal

    # BUY
    if is_advisory(strategy):
        # An advisory or practice idea places no order, so there is no cash or slot to protect and
        # nothing to serialise (and the sealed trial's practice evidence must not depend on a lock).
        return _process_buy(db, strategy, instrument, decision, mode, existing_positions, announce)

    # An order can follow, so the whole read-check-write section below is ONE critical section per
    # trading mode (services/entry_lock.py): a second entry waits, then sees this one's position instead
    # of the same free cash and the same last slot. Pending work is committed first so no row lock is
    # held while waiting. If the lock stays busy the entry is rejected, never placed.
    db.commit()
    try:
        with entry_lock(mode):
            # Anything read before the wait may be stale (the entry we waited for may have just bought
            # this very stock), so the position list is read again here, straight from the database.
            fresh_positions = list(
                db.execute(
                    select(Position)
                    .where(
                        Position.mode == mode,
                        Position.strategy_id == strategy.id,
                        Position.instrument_id == instrument.id,
                        Position.status == PositionStatus.OPEN,
                    )
                    .execution_options(populate_existing=True)
                )
                .scalars()
                .all()
            )
            # Re-checked inside the lock: a scan that held it before us may have just written the order.
            racing = _signal_by_key(db, make_signal_key(strategy, instrument, decision, mode, _now()))
            if racing is not None and (_is_settled(racing) or _has_order(db, racing.id)):
                return racing
            return _process_buy(db, strategy, instrument, decision, mode, fresh_positions, announce)
    except EntryLockBusy:
        signal = record_signal(db, strategy, instrument, decision, mode)
        signal.rejection_reason = (
            "Another entry was being placed at the same moment, so this one was skipped to keep the "
            "account limits safe. It will be looked at again at the next scan."
        )
        _mark_retryable(signal)
        db.commit()
        log.warning("execution.entry.lock_busy", symbol=instrument.tradingsymbol, mode=str(mode))
        return signal


def _process_buy(
    db: Session,
    strategy: Strategy,
    instrument: Instrument,
    decision,
    mode: str,
    existing_positions: list[Position],
    announce: bool = True,
) -> Signal:
    """The buy section of `process_decision`, unchanged: pyramiding rules, cash read, entry risk check,
    signal record, advisory handling, and the order. Callers that can place an order run it inside
    `entry_lock`."""
    existing_exposure = 0.0
    if existing_positions:
        # Pyramiding is opt-in per strategy, and only into a book that is
        # currently working — scaling into a loser is not pyramiding, it is
        # averaging down, which this deliberately does not do.
        total_unrealized = sum(p.unrealized_pnl or 0.0 for p in existing_positions)
        pyramiding_allowed = strategy.allow_pyramiding and total_unrealized > 0
        if not pyramiding_allowed:
            signal = record_signal(db, strategy, instrument, decision, mode)
            signal.rejection_reason = "Position already open"
            db.commit()
            return signal
        existing_exposure = risk.open_exposure_value(db, mode, strategy.id, instrument.id)

    total_value, cash = portfolio_value_and_cash(db, mode)
    verdict = risk.check_entry(
        db=db,
        mode=mode,
        instrument_id=instrument.id,
        price=decision.price,
        stop_loss=decision.stop_loss,
        portfolio_value=total_value,
        available_cash=cash,
        strategy=strategy,
        existing_exposure=existing_exposure,
    )

    signal = record_signal(db, strategy, instrument, decision, mode, verdict.quantity)

    if not verdict.allowed:
        signal.rejection_reason = verdict.reason
        if _is_practice_brain(db, strategy):
            # Kept as labelled practice evidence, but still not a risk event.
            _mark_blocked_by_risk(signal, verdict.rule, verdict.reason)
        else:
            # ---- risk events (portfolio risk layer) ----
            # Every check_entry rejection is also logged as a RiskEvent, committed
            # with the signal so the two cannot disagree. check_entry itself stays
            # write-free. (The two pre-filters above — ranked out, position already
            # open — are routine scan outcomes, not risk limits, and are not logged.)
            system_state.record_risk_event(
                db,
                mode=mode,
                rule=verdict.rule or "OTHER",
                reason=verdict.reason,
                strategy_id=strategy.id,
                instrument_id=instrument.id,
                symbol=instrument.tradingsymbol,
                amount_inr=verdict.amount_inr,
            )
        db.commit()
        log.info(
            "execution.entry.blocked",
            symbol=instrument.tradingsymbol,
            rule=verdict.rule,
            reason=verdict.reason,
        )
        return signal

    if is_advisory(strategy):
        signal.advisory_only = True
        if (
            decision.signal == SignalType.BUY
            and _is_practice_brain(db, strategy)
            and not (signal.features or {}).get(BLOCKED_BY_RISK_KEY)
        ):
            why = _beyond_reserved_slot(db, strategy, signal)
            if why is not None:
                _mark_beyond_slot(signal, why)
        db.commit()
        # A staged (brain) strategy's ideas are announced by its approvals
        # service instead; in practice mode they are not announced at all, so
        # the owner is never nudged to act on a practice idea.
        if announce and not is_staged(strategy):
            notifier.send_sync(
                _advisory_entry_message(instrument, decision, strategy, verdict.quantity, mode),
                "signal",
                kind=alert_policy.TRADE_IDEAS,
            )
        return signal

    if announce:  # a retried unfinished buy does not announce itself a second time
        notifier.send_sync(
            _signal_message(instrument, decision, strategy, verdict.quantity, mode),
            "signal",
            # An order follows this message: with real money it is never switched off or held.
            kind=alert_policy.TRADE_IDEAS if str(mode) == TradingMode.PAPER else None,
        )
    open_position(db, strategy, instrument, signal, verdict.quantity)
    return signal


def trail_stop(position: Position) -> None:
    """Ratchet the active stop up as the position moves favorably, keeping
    the same rupee distance below the highest price seen since entry that
    the strategy originally set at entry. Never moves the stop down.

    Added after the first six paper trades showed a real asymmetry: the one
    winner was cashed out on a 1-day confidence-exit, while three losers
    were held long enough to fall most of the way to their original,
    never-moving stop. `highest_price` was already being tracked on every
    tick for exactly this purpose — see its docstring on the Position model
    — but nothing ever read it. This closes that gap: once a trade is
    ahead, its downside tightens instead of staying fixed at the original
    entry-time risk.
    """
    if position.initial_stop_loss is None or position.stop_loss is None or position.highest_price is None:
        return
    distance = position.entry_price - position.initial_stop_loss
    if distance <= 0:
        return
    trailed = position.highest_price - distance
    if trailed > position.stop_loss:
        position.stop_loss = trailed


# How long a claim on a position's exit stays valid. Long enough that a live
# sell has settled or been rejected; short enough that a process killed
# between claiming and selling leaves the position unprotected for minutes,
# not until someone notices. Deliberately a module constant rather than a
# setting: it describes how long *this* code takes to finish placing an order,
# which is not a knob anyone should be tuning from an env file.
EXIT_CLAIM_TTL = timedelta(minutes=5)


class AlreadySelling(ValueError):
    """This position is closed, or someone else is selling it. The message is shown to the owner."""


def _claim_or_refuse(db: Session, position: Position, *, by_owner: bool = False, sells: bool = True) -> None:
    """_claim_exit for a caller that has to answer someone: raises AlreadySelling when refused."""
    if _claim_exit(db, position, by_owner=by_owner, sells=sells):
        return
    closed = position.status != PositionStatus.OPEN
    db.commit()  # gives back the row lock the refused claim still holds
    raise AlreadySelling(
        "Position is already closed"
        if closed
        else "This position is already being sold. Wait a few minutes, then check it again before you retry."
    )


@contextmanager
def _sole_seller(db: Session, position: Position, *, by_owner: bool):
    """Hold the sole right to sell for one sale. After an unexpected error the claim is left to expire, as in
    check_exits: whether the sale went out is then not known."""
    _claim_or_refuse(db, position, by_owner=by_owner)
    yield
    _release_exit(db, position)


def _book_sale_lock(db: Session, order: Order, position: Position) -> bool:
    """Lock and re-read both rows until the commit that books the sale. False when services/unfinished_sales
    has booked it already (#1234). The order comes first, as everywhere, so two bookers cannot deadlock."""
    db.refresh(order, with_for_update=True)
    db.refresh(position, with_for_update=True)
    return order.filled_at is None


def _is_unbooked_sale():
    """Sold, but the trade is not saved: `filled_at` is written only together with it (#1234)."""
    return and_(Order.status == OrderStatus.COMPLETE, Order.filled_at.is_(None))


def _is_lost_order():
    """A sale cut off half way: no broker id after EXIT_CLAIM_TTL, so nothing will ever finish it (#1234)."""
    return and_(
        func.coalesce(Order.broker_order_id, "") == "",
        Order.placed_at <= datetime.now(UTC) - EXIT_CLAIM_TTL,
    )


def _is_from_an_earlier_day():
    """Orders are for one day, so one still waiting from an earlier IST day may never be confirmed."""
    today = datetime.now(_IST).replace(hour=0, minute=0, second=0, microsecond=0)
    return Order.placed_at < today


def _has_pending_exit_order(db: Session, position: Position, *but_not) -> bool:
    """True while a sell for this position is still waiting at the broker.

    Only matters live: a Kite order comes back PENDING and is finished later
    by reconciliation, and `scaled_out_at` is set only once it fills. Without
    this check, the 60-second exit job would see the position still
    un-scaled-out and send a second half-sell every minute until the first
    one filled. Paper fills synchronously, so there it only finds a sale that
    was cut off half way.

    A filled sale that is not booked yet counts too, for everyone: the shares
    are gone, and services/unfinished_sales books it (#1234).
    """
    waiting = and_(Order.status.in_([OrderStatus.PENDING, OrderStatus.OPEN]), *but_not)
    return (
        db.execute(
            select(Order.id).where(
                Order.position_id == position.id,
                Order.transaction_type == TransactionType.SELL,
                or_(waiting, _is_unbooked_sale()),
            )
        ).first()
        is not None
    )


def _claim_exit(db: Session, position: Position, *, by_owner: bool = False, sells: bool = True) -> bool:
    """Take the sole right to sell this position, or refuse.

    Two independent things can decide to exit one position — this 60-second
    loop, and (once broker-held stops exist) the broker itself — and selling
    the same shares twice means an accidental short, not a tidy no-op. So no
    sell is sent without first claiming the position here.

    The claim is taken on a freshly re-read, row-locked copy and committed
    BEFORE the order goes out: claiming afterwards would leave open exactly
    the window this closes. The re-read also catches a position another path
    has closed since the loop picked it up, which is why the caller's in-
    memory copy is not enough. Pending mark-to-market edits are committed
    first — re-reading would otherwise discard them.

    `by_owner`: closing by hand is the only way out for a position whose sale
    was cut off half way (#1234), so such an old order does not refuse the
    owner. Real money is the exception: the broker may have that order, so it
    is never sold again, only recorded as sold (`sells=False`). That is also
    allowed over an order left waiting at the broker since an earlier day.
    """
    db.commit()
    db.refresh(position, with_for_update=True)

    if position.status != PositionStatus.OPEN:
        return False

    claimed_at = position.exit_in_progress_at
    if claimed_at is not None:
        # A row written through a path that stored a naive timestamp must not
        # crash the exit job on the comparison below.
        if claimed_at.tzinfo is None:
            claimed_at = claimed_at.replace(tzinfo=UTC)
        if datetime.now(UTC) - claimed_at < EXIT_CLAIM_TTL:
            log.info("execution.exit.already_claimed", position_id=position.id)
            return False

    but_not = []
    if by_owner:
        lost = _is_lost_order()
        if sells:
            but_not = [not_(and_(lost, Order.mode == TradingMode.PAPER))]
        else:
            but_not = [not_(or_(lost, _is_from_an_earlier_day()))]
    if _has_pending_exit_order(db, position, *but_not):
        return False

    position.exit_in_progress_at = datetime.now(UTC)
    # Remembered for _release_exit, which gives back this claim and no other.
    db.info.setdefault("exit_claims", {})[position.id] = position.exit_in_progress_at
    db.commit()
    return True


def _release_exit(db: Session, position: Position) -> None:
    """Give the claim back once the sell has settled, filled or not.

    A sell still resting at the broker keeps it: that order will finish
    through reconciliation, which releases the claim itself, and until then
    the position genuinely is being sold.

    Only this session's own claim is given back: reconciliation may have
    released it already, or it may have run out, and another seller may hold
    the position by now (#1233).
    """
    claim = db.info.get("exit_claims", {}).pop(position.id, None)
    db.commit()
    db.refresh(position, ["exit_in_progress_at"], with_for_update=True)
    still_ours = claim is not None and position.exit_in_progress_at == claim
    if still_ours and not _has_pending_exit_order(db, position):
        position.exit_in_progress_at = None
    db.commit()


def check_exits(db: Session) -> list[Trade]:
    """Evaluate stop-loss, target and time-stop conditions on open positions.

    Runs on the intraday schedule so a stop is honoured during the session
    rather than at the next daily scan — for a 5% stop that difference is
    material.

    Scoped to positions in the broker's current mode, plus every open
    advisory-strategy position regardless of mode — an advisory position
    never reaches close_position() below (it always hits the early
    "advisory" continue and just alerts), so including a live-mode one here
    while the broker is still in paper mode is safe and is exactly what
    keeps a manually-recorded real trade's price/trailing-stop/exit alerts
    updating on the same intraday schedule as everything else.

    Exits run even while new entries are halted (the kill switch) — halting
    must never trap capital in positions heading for their stops. They stop
    only if `system_state.exits_enabled` has been switched off, which is a
    separate, deliberate act: with exits off, no stop-loss, target or time
    stop fires, and a falling position can lose far more than its stop was
    set to allow. A loud warning is logged on every run while it is off.

    Order of checks on each price, first match wins: stop-loss, final
    target, time stop (all full exits), then the partial scale-out. The
    scale-out comes last on purpose:
    * a tick that is at or past the final target sells everything in one
      order — one depository fee — rather than selling half and then the
      other half a moment later at the same price;
    * a position past its time stop is closing anyway, so selling half of it
      first would only pay an extra fee;
    * a tick that scales out never also fully exits: after the partial sale
      the loop moves on, and the next price update judges the remainder.
    The time stop and the scale-out are per strategy (services/exit_policy.py);
    a strategy that sets neither keeps the 60-day stop and never scales out.

    No sell leaves this function without first claiming the position (see
    _claim_exit) — this loop is not the only thing that can decide to exit
    one, and two sells of the same shares is an accidental short.
    """
    if not system_state.get_state(db).exits_enabled:
        log.warning(
            "execution.check_exits.DISABLED",
            message="Exits are switched OFF — no stop-loss, target or time stop is being "
            "enforced. Open positions are unprotected until exits are re-enabled.",
        )
        return []

    broker = get_broker()
    mode = broker.mode
    positions = list(
        db.execute(
            select(Position)
            .join(Strategy, Strategy.id == Position.strategy_id, isouter=True)
            .where(
                Position.status == PositionStatus.OPEN,
                (Position.mode == mode) | ((Strategy.execution_mode == "advisory") | (Strategy.strategy_type == "long_term_value")),
            )
        )
        .scalars()
        .all()
    )
    if not positions:
        return []

    instruments = {p.instrument_id: db.get(Instrument, p.instrument_id) for p in positions}
    keys = [i.symbol_key for i in instruments.values() if i is not None]
    prices = broker.get_ltp(keys, db) if keys else {}

    closed: list[Trade] = []
    for position in positions:
        instrument = instruments.get(position.instrument_id)
        if instrument is None:
            continue
        price = prices.get(instrument.symbol_key)
        if price is None:
            continue

        record_price(position, price)

        trail_stop(position)

        policy = exit_policy_for_strategy(position.strategy)
        # is_advisory() (not a raw execution_mode check) so a long-term-value
        # position is always treated as advisory here too, even if its row
        # was ever misconfigured as execution_mode="auto" — otherwise this
        # one path (the scale-out branch just below) would be the one place
        # that safety rule doesn't hold.
        # A brain position (staged type) is the exception: the owner approved
        # its order, so v1 protects it with real exits.
        position_is_advisory = exits_are_advisory(position.strategy)
        # A position whose exits are real is only ever sold through the broker
        # of its own book. The query above admits an other-book position only
        # through its advisory row (in practice a brain position after the bot
        # switched paper/live); it gets a one-off alert instead of a sale.
        other_book = not position_is_advisory and position.mode != mode

        reason = exit_reason_for(position, price, policy, datetime.now(UTC))

        if reason is None:
            if position_is_advisory or other_book:
                # Advisory positions are the user's own; only the full-exit
                # alerts above apply to them.
                continue
            sell = scale_out_quantity(
                policy,
                entry_price=position.entry_price,
                price=price,
                quantity=position.quantity,
                already_scaled_out=position.scaled_out_at is not None,
            )
            if sell and _claim_exit(db, position):
                # Again on the re-read row: another seller may have taken this half since the loop read it.
                sell = scale_out_quantity(
                    policy,
                    entry_price=position.entry_price,
                    price=price,
                    quantity=position.quantity,
                    already_scaled_out=position.scaled_out_at is not None,
                )
                if sell:
                    trade = close_position(
                        db, position, price, ExitReason.SCALE_OUT, quantity=sell, claimed=True
                    )
                    if trade:
                        closed.append(trade)
                _release_exit(db, position)
            continue

        if position_is_advisory:
            # Alert once, not every 60s — the position stays open until the
            # user records the exit via manual_close_position().
            if position.advisory_alert_sent_at is None and _may_attempt(("exit", position.id)):
                delivered = notifier.send_sync(
                    _advisory_exit_message(instrument, position, reason, position.mode or mode), "signal"
                )
                # The flag means "delivered" (or undeliverable by design); a failed send is tried again after
                # the retry gap (#480). The app derives "exit" from the price (exit_alert_due).
                if _alert_settled(db, delivered, "signal"):
                    position.advisory_alert_sent_at = datetime.now(UTC)
                    _ALERT_ATTEMPTS.pop(("exit", position.id), None)
            continue

        if other_book:
            if position.advisory_alert_sent_at is None and _may_attempt(("exit", position.id)):
                delivered = notifier.send_sync(
                    _advisory_exit_message(
                        instrument, position, reason, position.mode,
                        note=_other_book_note(position.mode, mode),
                    ),
                    "signal",
                )
                if _alert_settled(db, delivered, "signal"):
                    position.advisory_alert_sent_at = datetime.now(UTC)
                    _ALERT_ATTEMPTS.pop(("exit", position.id), None)
            continue

        if not _claim_exit(db, position):
            continue

        trade = close_position(db, position, price, reason, claimed=True)
        if trade:
            closed.append(trade)
        _release_exit(db, position)

    db.commit()
    return closed


def reconcile_pending_orders(db: Session) -> dict[str, int]:
    """Catch up every order still PENDING/OPEN against its real broker status.

    The gap this closes: KiteBroker.place_order() always returns PENDING —
    Kite's REST API confirms an order was *accepted*, never that it filled —
    so open_position()/close_position() defer creating the Position/Trade
    until "the reconciliation job" (their own comment) checks back. That job
    never existed; the only thing that did was the /orders/sync endpoint,
    and even that only patched the Order row's status without ever finishing
    the Position/Trade it was blocking on. Net effect: a live order could
    fill for real at Zerodha — real money, real shares — while the app
    stayed permanently unaware it existed. This is what actually finishes
    the job, called from both that endpoint and job_reconcile_orders.

    A no-op for paper mode, since PaperBroker fills synchronously and never
    leaves an order non-terminal in the first place.

    The owner's real My Holdings orders are live while the bot is on paper,
    so the pass over the bot's own mode never sees them. A second pass checks
    those with the Kite broker directly.
    """
    broker = get_broker()
    counts = {"checked": 0, "filled": 0, "failed": 0, "unchanged": 0}
    _reconcile_orders(db, broker, _waiting_orders(db, broker.mode), counts)
    # The bot's own pass is kept even if the real-holdings pass below fails.
    db.commit()

    if broker.mode != TradingMode.LIVE:
        try:
            real = _waiting_real_holding_orders(db)
            if real:
                from swing_trade_ml.brokers.kite import kite_broker

                if kite_broker.load_session(db):
                    _reconcile_orders(db, kite_broker, real, counts)
                else:
                    log.warning("execution.reconcile.real_holdings_no_session", waiting=len(real))
            db.commit()
        except Exception:
            # Drop only this pass's unsaved half-done work; an order it did not
            # finish stays waiting and is checked again next tick.
            log.exception("execution.reconcile.real_holdings_failed")
            db.rollback()

    log.info("execution.reconcile.done", **counts)
    return counts


_WAITING = (OrderStatus.PENDING, OrderStatus.OPEN)


def _waiting_orders(db: Session, mode: str) -> list[Order]:
    return list(
        db.execute(
            select(Order).where(
                Order.mode == mode,
                Order.status.in_(_WAITING),
                Order.broker_order_id.isnot(None),
                Order.broker_order_id != "",
            )
        )
        .scalars()
        .all()
    )


def _waiting_real_holding_orders(db: Session) -> list[Order]:
    return list(
        db.execute(
            select(Order)
            .join(Strategy, Strategy.id == Order.strategy_id)
            .where(
                Strategy.name == REAL_TRADING_STRATEGY_NAME,
                Order.mode == TradingMode.LIVE,
                Order.status.in_(_WAITING),
                Order.broker_order_id.isnot(None),
                Order.broker_order_id != "",
            )
        )
        .scalars()
        .all()
    )


def _reconcile_orders(db: Session, broker, orders: list[Order], counts: dict[str, int]) -> None:
    for order in orders:
        counts["checked"] += 1
        result = broker.get_order_status(order.broker_order_id, db)
        if result is None or result.status == order.status:
            counts["unchanged"] += 1
            continue

        # The job and the order-sync endpoint can both hold this order as waiting. The first one here books
        # the fill; the other waits for its commit and then sees nothing is left to do (#1233).
        db.refresh(order, with_for_update=True)
        if order.status not in _WAITING or order.status == result.status:
            db.commit()
            counts["unchanged"] += 1
            continue

        order.status = result.status
        order.filled_quantity = result.filled_quantity
        order.average_price = result.average_price
        order.status_message = result.message

        if result.status == OrderStatus.COMPLETE:
            order.filled_at = order.filled_at or datetime.now(UTC)
            _finish_reconciled_order(db, order, result)
            counts["filled"] += 1
        elif result.status in (OrderStatus.REJECTED, OrderStatus.CANCELLED):
            if result.filled_quantity and result.average_price:
                # Some shares went through before the rest were cancelled:
                # those are real and must be recorded, not dropped.
                order.filled_at = order.filled_at or datetime.now(UTC)
                _finish_reconciled_order(db, order, result)
                notifier.send_sync(
                    f"{_symbol_for(db, order)}: {result.filled_quantity} of {order.quantity} "
                    "shares went through; the rest were cancelled.",
                    "fill",
                )
                counts["filled"] += 1
            else:
                _fail_reconciled_order(db, order, result)
                counts["failed"] += 1
        db.commit()  # one order at a time, so no lock is held while the broker is asked about the next one


def _symbol_for(db: Session, order: Order) -> str:
    instrument = db.get(Instrument, order.instrument_id)
    return instrument.tradingsymbol if instrument is not None else f"instrument {order.instrument_id}"


def _finish_reconciled_order(db: Session, order: Order, result: OrderResult, send_sale=None) -> None:
    """An order just reached COMPLETE that placement couldn't finish
    synchronously — do the part it deferred: create the Position for an
    entry, close it for a full exit, or record the slice sold for a partial
    (scale-out) exit while leaving it open. Idempotent — safe to call again
    if a later tick somehow sees the same transition twice.

    `send_sale(text, event)` takes the message about a sale instead of the
    notifier, for a caller that must not wait for it."""
    send_sale = send_sale or notifier.send_sync
    instrument = db.get(Instrument, order.instrument_id)
    if instrument is None:
        log.error("execution.reconcile.instrument_missing", order_id=order.id)
        return

    fill_price = result.average_price or order.price
    if fill_price is None:
        log.error("execution.reconcile.no_fill_price", order_id=order.id)
        return

    filled_qty = result.filled_quantity or order.quantity

    # Only estimate what the broker did not tell us. Previously this
    # overwrote whatever the broker reported with the *paper* model's guess,
    # so a real fill's real charges were discarded in favour of an
    # approximation — and nothing said so.
    if result.brokerage or result.taxes:
        brokerage, taxes = result.brokerage, result.taxes
    else:
        brokerage, taxes = compute_charges(fill_price * filled_qty, order.transaction_type)
        if order.mode == TradingMode.LIVE:
            # Kite's order API does not return the charge breakdown, so a live
            # fill genuinely has to be estimated. Say so, rather than letting
            # an estimate masquerade as a settled figure in the P&L.
            log.info(
                "execution.reconcile.charges_estimated",
                order_id=order.id,
                brokerage=brokerage,
                taxes=taxes,
            )

    order.brokerage = brokerage
    order.taxes = taxes
    result.brokerage = brokerage
    result.taxes = taxes

    if order.transaction_type == TransactionType.BUY:
        if order.position_id is not None:
            return  # already finished
        signal = db.get(Signal, order.signal_id) if order.signal_id else None
        strategy = db.get(Strategy, order.strategy_id) if order.strategy_id else None
        if strategy is None:
            log.error("execution.reconcile.strategy_missing", order_id=order.id)
            return

        stop_loss = signal.stop_loss if signal else None
        take_profit = signal.take_profit if signal else None
        is_my_holdings = signal is None and strategy.name == REAL_TRADING_STRATEGY_NAME
        if is_my_holdings:
            stop_loss = round(fill_price * (1 - REAL_HOLDING_STOP_PCT), 2)
            take_profit = round(fill_price * (1 + REAL_HOLDING_TARGET_PCT), 2)

        position = _finalize_open_position(
            db, strategy, instrument, order.mode, filled_qty, fill_price, brokerage, taxes,
            stop_loss,
            take_profit,
            order.filled_at or datetime.now(UTC),
            signal.confidence if signal else None,
            signal=signal,
        )
        order.position_id = position.id
        if is_my_holdings and instrument.tradingsymbol not in (strategy.symbols or []):
            # Same as Import from Kite: the strategy's universe is what the
            # model reads daily, and a hand-bought stock is rarely watchlisted.
            strategy.symbols = sorted({*(strategy.symbols or []), instrument.tradingsymbol})
        if signal is not None:
            signal.was_executed = True

        log.info(
            "execution.reconcile.entry_filled",
            symbol=instrument.tradingsymbol, order_id=order.id, price=fill_price, qty=filled_qty,
        )
        notifier.send_sync(
            _entry_message(instrument, position, signal, result, order.mode),
            "fill",
            kind=_buy_alert_kind(order.mode),
        )
    else:
        if order.position_id is None:
            log.error("execution.reconcile.exit_without_position", order_id=order.id)
            return
        position = db.get(Position, order.position_id)
        if position is not None:
            # The copy in memory may be from before a recorded sale.
            db.refresh(position, with_for_update=True)
        if position is None or position.status != PositionStatus.OPEN:
            return  # already closed some other way

        closed_at = order.filled_at or datetime.now(UTC)

        # Idempotency for a SELL cannot be "did this shrink the position",
        # because the first call already does that shrinking — a retry then
        # sees filled_qty == the now-smaller position.quantity and falls
        # through to the full-close branch below, double-booking the trade.
        # A prior Trade for this exact (position, exit moment, quantity) is
        # the one signal that survives the position having already mutated.
        already_recorded = db.execute(
            select(Trade.id).where(
                Trade.position_id == position.id,
                Trade.exit_at == closed_at,
                Trade.quantity == filled_qty,
            )
        ).first()
        if already_recorded is not None:
            return

        # Saved together with the booking below. A claim taken after this order was placed is another
        # seller's, whose own sale is under way: it stays (#1234).
        claimed_at = position.exit_in_progress_at
        if claimed_at is not None and claimed_at <= order.placed_at:
            position.exit_in_progress_at = None

        if filled_qty < position.quantity:
            # A partial exit order. The only thing that places one is the
            # first-target scale-out in check_exits, so it is recorded as
            # that — and the position stays open holding the rest. Treating
            # it as a full close (as this branch used to for every sell)
            # would mark shares still held at the broker as sold.
            # A partial exit that carries no reason of its own can only be the
            # first-target scale-out: nothing else places one.
            partial_reason = ExitReason(order.exit_reason) if order.exit_reason else ExitReason.SCALE_OUT
            trade = _finalize_partial_close(
                db, position, instrument, filled_qty, fill_price, brokerage, taxes,
                partial_reason, closed_at,
            )
            log.info(
                "execution.reconcile.partial_exit_filled",
                symbol=instrument.tradingsymbol, order_id=order.id, price=fill_price,
                qty=filled_qty, remaining=position.quantity,
            )
            send_sale(
                _partial_exit_message(
                    instrument, trade, position, partial_reason, order.mode, _book(position)
                ),
                "fill",
            )
            # Still open, holding the rest — and now sellable again.
            return

        # The reason the exit was placed for, not a blanket MANUAL. Grading
        # exit quality is only possible if a stop-loss, a target hit and a
        # time stop are still distinguishable once they have been through
        # reconciliation. MANUAL stays the honest answer for a sell that
        # carries no reason of ours — one the user initiated themselves.
        exit_reason = ExitReason(order.exit_reason) if order.exit_reason else ExitReason.MANUAL
        trade = _finalize_close_position(
            db, position, instrument, fill_price, brokerage, taxes,
            exit_reason, closed_at,
        )
        log.info(
            "execution.reconcile.exit_filled",
            symbol=instrument.tradingsymbol, order_id=order.id, price=fill_price,
            reason=str(exit_reason),
        )
        send_sale(_exit_message(instrument, trade, exit_reason, order.mode, _book(position)), "fill")


def _fail_reconciled_order(db: Session, order: Order, result: OrderResult) -> None:
    """An order that was never going to fill — surfaced as a signal rejection
    (for an entry) so its history stays honest, and always as a Telegram
    alert, since a rejected live order is exactly the kind of thing that
    must not fail silently."""
    if order.signal_id:
        signal = db.get(Signal, order.signal_id)
        if signal is not None:
            signal.rejection_reason = result.message or f"Order {result.status}"

    if order.transaction_type == TransactionType.SELL and order.position_id is not None:
        # The sell that claimed this position is never going to fill, so the
        # claim has to go with it — otherwise one rejected order silently
        # disables the position's stop-loss until the claim goes stale.
        position = db.get(Position, order.position_id)
        if position is not None:
            position.exit_in_progress_at = None

    log.warning(
        "execution.reconcile.order_failed",
        order_id=order.id, status=str(result.status), message=result.message,
    )
    notifier.send_sync(
        f"⚠️ <b>Order {result.status}</b> — {_symbol_for(db, order)}, "
        f"order {order.id}\n{result.message or 'No reason given.'}",
        "error",
    )


# ------------------------------------------------------------- messages --


def _signal_message(instrument, decision, strategy, quantity, mode) -> str:
    icon = {"BUY": "🟢", "SELL": "🔴", "EXIT": "🟠"}.get(str(decision.signal), "⚪")
    badge = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    lines = [
        f"{icon} <b>{decision.signal} · {instrument.tradingsymbol}</b>  ({badge})",
        "",
        f"Price: <b>₹{decision.price:,.2f}</b>",
        f"Quantity: <b>{quantity:,}</b>  (₹{decision.price * quantity:,.0f})",
    ]
    if decision.confidence is not None:
        lines.append(f"Confidence: <b>{decision.confidence:.1%}</b>")
    if decision.stop_loss:
        lines.append(
            f"Stop: ₹{decision.stop_loss:,.2f}  ({decision.stop_loss / decision.price - 1:+.1%})"
        )
    if decision.take_profit:
        lines.append(
            f"Target: ₹{decision.take_profit:,.2f}  "
            f"({decision.take_profit / decision.price - 1:+.1%})"
        )
    lines += ["", f"Strategy: <i>{strategy.name}</i>", f"Reason: {decision.reason}"]
    return "\n".join(lines)


def _buy_alert_kind(mode: str) -> str | None:
    """A paper buy message may be switched off by the owner; a real-money buy never can."""
    return alert_policy.PAPER_BUYS if str(mode) == TradingMode.PAPER else None


def _entry_message(instrument, position, signal, result, mode) -> str:
    badge = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    return (
        f"✅ <b>ENTERED · {instrument.tradingsymbol}</b>  ({badge})\n\n"
        f"BUY <b>{position.quantity:,}</b> @ <b>₹{position.entry_price:,.2f}</b>\n"
        f"Value: ₹{position.entry_price * position.quantity:,.2f}\n"
        f"Charges: ₹{result.brokerage + result.taxes:,.2f}\n"
        f"Stop: ₹{position.stop_loss or 0:,.2f}  ·  Target: ₹{position.take_profit or 0:,.2f}\n"
        f"Order: <code>{result.broker_order_id}</code>"
    )


def _book(position) -> str:
    """Which book a sell came from, for the alert: 'Bot' or 'Testing'."""
    return sell_labels.book_label(position.strategy.name if getattr(position, "strategy", None) else None)


def _badge(mode, book: str | None) -> str:
    base = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    return f"{base} · {book}" if book else base


def _exit_message(instrument, trade, reason, mode, book: str | None = None) -> str:
    icon = "🎯" if trade.net_pnl >= 0 else "🛑"
    badge = _badge(mode, book)
    return (
        f"{icon} <b>CLOSED · {instrument.tradingsymbol}</b>  ({badge})\n\n"
        f"Entry ₹{trade.entry_price:,.2f} → Exit ₹{trade.exit_price:,.2f}\n"
        f"Quantity: {trade.quantity:,}\n"
        f"P&amp;L: <b>₹{trade.net_pnl:,.2f}</b>  (<b>{trade.return_pct:+.2%}</b>)\n"
        f"Held: {trade.holding_days} days\n"
        f"Reason: {reason}"
    )


def _partial_exit_message(instrument, trade, position, reason, mode, book: str | None = None) -> str:
    """Plain English on purpose — the owner reads these on a phone without a
    trading background, so "stop-loss" becomes "sell-if-wrong price"."""
    badge = _badge(mode, book)
    symbol = instrument.tradingsymbol
    held_before = trade.quantity + position.quantity
    portion = "half" if trade.quantity * 2 == held_before else f"{trade.quantity:,} of {held_before:,} shares"
    gain = trade.exit_price / trade.entry_price - 1 if trade.entry_price else 0.0

    headline = f"Sold {portion} of {symbol} at {gain:+.1%}"
    stop = position.stop_loss
    if reason == ExitReason.SCALE_OUT and stop is not None:
        if abs(stop - position.entry_price) < 0.005:
            headline += " and moved its sell-if-wrong price up to what you paid"
        else:
            headline += f" — its sell-if-wrong price is ₹{stop:,.2f}, already above what you paid"
    lines = [
        f"💰 <b>BOOKED PART PROFIT · {symbol}</b>  ({badge})",
        "",
        f"{headline}.",
        "",
        f"Sold {trade.quantity:,} at ₹{trade.exit_price:,.2f} (bought at ₹{trade.entry_price:,.2f})",
        f"Profit on those, after charges: <b>₹{trade.net_pnl:,.2f}</b>",
        f"Still holding {position.quantity:,}"
        + (f", aiming for ₹{position.take_profit:,.2f}" if position.take_profit else ""),
    ]
    return "\n".join(lines)


def _manual_entry_message(instrument, position, mode) -> str:
    badge = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    return (
        f"✅ <b>RECORDED · {instrument.tradingsymbol}</b>  ({badge})\n\n"
        f"BUY <b>{position.quantity:,}</b> @ <b>₹{position.entry_price:,.2f}</b>  "
        f"(self-reported fill)\n"
        f"Value: ₹{position.entry_price * position.quantity:,.2f}\n"
        f"Charges: ₹{position.total_charges:,.2f}\n"
        f"Stop: ₹{position.stop_loss or 0:,.2f}  ·  Target: ₹{position.take_profit or 0:,.2f}"
    )


def _advisory_entry_message(instrument, decision, strategy, quantity, mode) -> str:
    badge = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    lines = [
        f"🔔 <b>RECOMMENDATION · {instrument.tradingsymbol}</b>  ({badge})",
        "",
        f"Suggested price: <b>₹{decision.price:,.2f}</b>",
        f"Suggested quantity: <b>{quantity:,}</b>  (₹{decision.price * quantity:,.0f})",
    ]
    if decision.confidence is not None:
        lines.append(f"Confidence: <b>{decision.confidence:.1%}</b>")
    if decision.stop_loss:
        lines.append(
            f"Stop: ₹{decision.stop_loss:,.2f}  ({decision.stop_loss / decision.price - 1:+.1%})"
        )
    if decision.take_profit:
        lines.append(
            f"Target: ₹{decision.take_profit:,.2f}  "
            f"({decision.take_profit / decision.price - 1:+.1%})"
        )
    lines += [
        "",
        "Enter at tomorrow's ~09:15 IST open, at/near this price, or as a "
        "limit order at it — the model only judges completed daily bars, it "
        "has no intraday timing signal beyond that.",
        "",
        f"Strategy: <i>{strategy.name}</i>",
        f"Reason: {decision.reason}",
        "",
        "Took this trade? Record it: POST /portfolio/positions/manual",
    ]
    return "\n".join(lines)


def _advisory_exit_message(instrument, position, reason, mode, note: str | None = None) -> str:
    badge = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    return (
        f"🔔 <b>EXIT RECOMMENDED · {instrument.tradingsymbol}</b>  ({badge})\n\n"
        f"Reason: {_exit_reason_words(reason)}\n"
        + (f"{note}\n" if note else "")
        + f"Entry: ₹{position.entry_price:,.2f}  ·  Current: ₹{position.current_price or 0:,.2f}\n"
        f"Quantity: {position.quantity:,}\n\n"
        "Sold it? Record the sale in the app."
    )


_EXIT_REASON_WORDS = {
    "STOP_LOSS_HIT": "Stop-loss hit",
    "TARGET_HIT": "Target reached",
    "TIME_STOP": "Time limit reached",
    "SIGNAL_EXIT": "The model now says sell",
    "RISK_LIMIT": "A risk limit was reached",
    "MANUAL": "Closed by hand",
}


def _exit_reason_words(reason) -> str:
    """The exit reason in plain English; a code nobody mapped yet is shown as words, never as the raw code."""
    code = str(reason)
    return _EXIT_REASON_WORDS.get(code) or code.replace("_", " ").capitalize()


#: A failed alert is tried again no sooner than this (per position and alert), so a message that was
#: delivered but whose reply timed out cannot repeat every minute. In memory: resets on a worker restart.
ALERT_RETRY_MINUTES = 15
_ALERT_ATTEMPTS: dict[tuple[str, int], datetime] = {}


def _alert_now() -> datetime:
    return datetime.now(UTC)


def _may_attempt(key: tuple[str, int]) -> bool:
    """True for the first try and again once the retry gap has passed; records the try."""
    now = _alert_now()
    last = _ALERT_ATTEMPTS.get(key)
    if last is not None and now - last < timedelta(minutes=ALERT_RETRY_MINUTES):
        return False
    _ALERT_ATTEMPTS[key] = now
    return True


def _alert_settled(db: Session, delivered: bool, event: str, kind: str | None = None) -> bool:
    """True when an alert's flag may be set: Telegram took the message (a held one counts, it will go out),
    or nothing can be delivered by design (notifications off or not configured, the event type left out, or
    the owner switched this kind off), so a retry would repeat for ever. A real delivery failure is False:
    the flag stays unset and the next run tries again (#480). Never raises."""
    if delivered:
        return True
    try:
        if not notifier.can_deliver(event, kind):
            return True
        if kind is not None and kind in alert_settings.load(db).disabled:
            return True
    except Exception as exc:  # noqa: BLE001 - when in doubt, retry rather than lose the alert
        log.warning("alerts.settle_check_failed", error=str(exc))
    return False


def _other_book_note(position_mode: str, bot_mode: str) -> str:
    return (
        f"This position belongs to the {position_mode} book while the bot is in {bot_mode} "
        "mode, so it is not sold automatically."
    )


def _score_band_message(
    instrument, position, current_confidence, band, mode, baseline=None, baseline_label="entered"
) -> str:
    """`baseline`/`baseline_label` let the brain path say "first tracked" with
    its own first score, since a brain position's entry number can be a
    different kind of score than the daily one."""
    badge = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    start = baseline if baseline_label != "entered" else position.entry_confidence
    entry = f"{start:.0%}" if start is not None else "—"
    return (
        f"📉 <b>SCORE SLIPPING · {instrument.tradingsymbol}</b>  ({badge})\n\n"
        f"Score: {baseline_label} <b>{entry}</b> → now <b>{current_confidence:.0%}</b> "
        f"({score_history.BAND_LABELS[band]})\n\n"
        f"The score is the model's current read on the stock, not a promise. "
        f"This is a heads-up, not a sell order — open the stock in TradeMind to see "
        f"the day-by-day trail and the brain's view.\n\n"
        f"Entry: ₹{position.entry_price:,.2f}  ·  "
        f"Current: ₹{position.current_price or position.entry_price:,.2f}\n"
        f"Stop: ₹{position.stop_loss or 0:,.2f}  ·  Target: ₹{position.take_profit or 0:,.2f}"
    )


def _confidence_decay_message(instrument, position, current_confidence, mode) -> str:
    badge = "📝 PAPER" if mode == "paper" else "💰 <b>LIVE</b>"
    drop = (position.entry_confidence or 0.0) - current_confidence
    return (
        f"⚠️ <b>CONFIDENCE FALLING · {instrument.tradingsymbol}</b>  ({badge})\n\n"
        f"Entry confidence: <b>{position.entry_confidence:.0%}</b> → now "
        f"<b>{current_confidence:.0%}</b>  (down {drop:.0%})\n\n"
        f"This is a warning, not an exit — price hasn't hit the stop or target, "
        f"but the model's conviction is fading before either of those trigger. "
        f"Your call whether to trim or wait.\n\n"
        f"Entry: ₹{position.entry_price:,.2f}  ·  "
        f"Current: ₹{position.current_price or position.entry_price:,.2f}\n"
        f"Stop: ₹{position.stop_loss or 0:,.2f}  ·  Target: ₹{position.take_profit or 0:,.2f}"
    )
