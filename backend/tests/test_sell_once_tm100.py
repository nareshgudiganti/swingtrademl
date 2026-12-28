"""TM-100 (#1233): a position is sold, or recorded as sold, once, whoever asks and in whatever order.

Each seller has its own database connection. "Late": the second seller starts after the first claimed the
position and before its sale is saved. "Stale": it read the position as open before the first one finished.
Paper mode, made-up stock, no Kite.
"""

from __future__ import annotations

import contextlib
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import test_exit_check_concurrency
import test_real_holdings_orders
from swing_trade_ml.brokers.base import OrderResult
from swing_trade_ml.brokers.kite import kite_broker
from swing_trade_ml.brokers.paper import PaperBroker
from swing_trade_ml.core.enums import (
    ExitReason,
    OrderStatus,
    PositionStatus,
    SignalType,
    TransactionType,
)
from swing_trade_ml.db.models.market import Instrument, Quote
from swing_trade_ml.db.models.trading import Order, Position, Signal, Strategy, Trade
from swing_trade_ml.services import execution, holdings_sync, real_orders
from swing_trade_ml.strategies.base import SignalDecision
from test_broker_stop_groundwork import _open

losing_position = test_exit_check_concurrency.losing_position  # the fixture: price 880, stop 900
ready = (
    test_real_holdings_orders.ready
)  # the fixture: Zerodha replaced by a stand-in, real orders switched on
HEADERS = {"X-API-Key": "test-api-key"}


@pytest.fixture
def new_session(db_engine):
    return lambda: Session(db_engine, expire_on_commit=False, autoflush=False)  # as in db/session.py


def _check(db, _pid):
    execution.check_exits(db)


def _close(db, pid):
    execution.close_position(db, db.get(Position, pid), None, ExitReason.MANUAL, by_owner=True)


def _record(db, pid):
    execution.manual_close_position(db, db.get(Position, pid), 880.0)


def _signal(db, pid):
    position = db.get(Position, pid)
    execution.process_decision(
        db,
        db.get(Strategy, position.strategy_id),
        db.get(Instrument, position.instrument_id),
        SignalDecision(signal=SignalType.EXIT, price=880.0, confidence=0.9, reason="test exit"),
    )


def _run(new_session, seller, pid):
    """One seller on its own connection. Being refused is a correct answer; any other error is not."""
    with new_session() as db, contextlib.suppress(execution.AlreadySelling):
        seller(db, pid)


def _sales(new_session, pid):
    with new_session() as db:
        sells = db.scalars(
            select(Order).where(Order.position_id == pid, Order.transaction_type == TransactionType.SELL)
        ).all()
        trades = db.scalars(select(Trade).where(Trade.position_id == pid)).all()
        return db.get(Position, pid), sells, trades


def _during_first_sale(monkeypatch, action):
    """Run `action` once, while the first seller's order is on its way to the broker."""
    real, started = PaperBroker.place_order, []

    def place_order(self, request, db):
        if not started:
            started.append(True)
            action()
        return real(self, request, db)

    # On the class: undoing a change on the shared broker object would hide later tests' own stand-ins.
    monkeypatch.setattr(PaperBroker, "place_order", place_order)


@pytest.mark.parametrize("late", [_close, _signal, _record], ids=["close", "scan exit", "recorded sale"])
def test_a_seller_that_arrives_during_a_stop_loss_sale_is_refused(
    new_session,
    losing_position,
    monkeypatch,
    late,
):
    _during_first_sale(monkeypatch, lambda: _run(new_session, late, losing_position))
    _run(new_session, _check, losing_position)
    position, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), len(trades)) == (1, 1)
    assert position.status == PositionStatus.CLOSED and position.exit_reason == ExitReason.STOP_LOSS_HIT


@pytest.mark.parametrize("first", [_close, _signal], ids=["close", "scan exit"])
@pytest.mark.parametrize("late", [_check, _close, _record], ids=["check", "close", "recorded sale"])
def test_a_seller_that_arrives_during_a_close_or_scan_exit_is_refused(
    new_session,
    losing_position,
    monkeypatch,
    first,
    late,
):
    _during_first_sale(monkeypatch, lambda: _run(new_session, late, losing_position))
    _run(new_session, first, losing_position)
    _, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), len(trades)) == (1, 1)


@pytest.mark.parametrize("stale", [_close, _record], ids=["close", "recorded sale"])
def test_a_seller_with_an_old_copy_of_a_sold_position_is_refused(
    new_session,
    losing_position,
    stale,
):
    with new_session() as db:
        old_copy = db.get(Position, losing_position)  # kept, or the seller below would load a new one
        db.commit()
        _run(new_session, _check, losing_position)
        assert old_copy.status == PositionStatus.OPEN
        with pytest.raises(execution.AlreadySelling, match="already closed"):
            stale(db, losing_position)
    _, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), len(trades)) == (1, 1)


def test_four_closes_at_the_same_moment_sell_once(new_session, losing_position):
    ready, errors = threading.Barrier(4, timeout=20), []

    def close():
        try:
            with new_session() as db:
                assert db.get(Position, losing_position).status == PositionStatus.OPEN
                ready.wait()
                with contextlib.suppress(execution.AlreadySelling):
                    _close(db, losing_position)
        except Exception as exc:  # noqa: BLE001 - shown by the assert below
            errors.append(repr(exc))

    threads = [threading.Thread(target=close) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == [] and not any(t.is_alive() for t in threads)
    _, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), len(trades)) == (1, 1)


def test_the_half_sale_is_worked_out_again_after_the_claim(
    new_session,
    losing_position,
    monkeypatch,
):
    """Another seller took the first half after this check read the position."""
    with new_session() as db:
        position = db.get(Position, losing_position)
        position.strategy.params = {"scale_out_at_pct": 0.05, "scale_out_fraction": 0.5}
        db.scalars(select(Quote).where(Quote.instrument_id == position.instrument_id)).one().last_price = 1060
        db.commit()
    real_ltp, started = PaperBroker.get_ltp, []

    def get_ltp(self, keys, db):
        prices = real_ltp(self, keys, db)
        if not started:
            started.append(True)
            _run(new_session, _check, losing_position)
        return prices

    monkeypatch.setattr(PaperBroker, "get_ltp", get_ltp)
    _run(new_session, _check, losing_position)
    position, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), len(trades), position.quantity) == (1, 1, 10)
    assert position.status == PositionStatus.OPEN and position.exit_in_progress_at is None


def test_a_refused_order_gives_the_position_back_to_the_next_check(
    new_session,
    losing_position,
    monkeypatch,
):
    real = PaperBroker.place_order
    refused = OrderResult(broker_order_id="X", status=OrderStatus.REJECTED, message="made up")
    monkeypatch.setattr(PaperBroker, "place_order", lambda self, request, db: refused)
    _run(new_session, _close, losing_position)
    monkeypatch.setattr(PaperBroker, "place_order", real)
    _run(new_session, _check, losing_position)
    position, _, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.CLOSED and len(trades) == 1


def test_a_long_term_position_refused_for_its_strategy_is_not_left_claimed(
    new_session,
    losing_position,
):
    with new_session() as db:
        position = db.get(Position, losing_position)
        position.strategy.strategy_type = "long_term_value"
        db.commit()
        with pytest.raises(ValueError, match="advisory only"):
            _close(db, losing_position)
    position, sells, _ = _sales(new_session, losing_position)
    assert position.exit_in_progress_at is None and sells == []


def _lost_order(new_session, pid, minutes, mode="paper"):
    """A sale cut off half way (TM-101): the order is saved and never got a broker id."""
    at = datetime.now(UTC) - timedelta(minutes=minutes)
    with new_session() as db:
        position = db.get(Position, pid)
        position.exit_in_progress_at = at
        db.add(
            Order(
                strategy_id=position.strategy_id,
                position_id=pid,
                instrument_id=position.instrument_id,
                mode=mode,
                transaction_type=TransactionType.SELL,
                quantity=position.quantity,
                status=OrderStatus.PENDING,
                placed_at=at,
            )
        )
        db.commit()


@pytest.mark.parametrize("seller", [_close, _record], ids=["close", "recorded sale"])
def test_the_owner_can_still_close_a_position_with_an_old_unfinished_sale(
    new_session,
    losing_position,
    seller,
):
    """Until TM-101 is fixed, closing by hand is the only way out for such a position."""
    _lost_order(new_session, losing_position, minutes=6)
    with new_session() as db:
        seller(db, losing_position)
    position, _, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.CLOSED and len(trades) == 1


@pytest.mark.parametrize("seller", [_close, _record], ids=["close", "recorded sale"])
def test_an_unfinished_sale_of_the_last_minutes_blocks_the_owner_too(
    new_session,
    losing_position,
    seller,
):
    _lost_order(new_session, losing_position, minutes=1)
    with new_session() as db, pytest.raises(execution.AlreadySelling, match="already being sold"):
        seller(db, losing_position)
    assert _sales(new_session, losing_position)[2] == []


def test_real_money_is_never_sold_over_an_unfinished_order(new_session, losing_position):
    """The broker may have that order. The sale can still be recorded, which sells nothing."""
    _lost_order(new_session, losing_position, minutes=60, mode="live")
    with new_session() as db:
        with pytest.raises(execution.AlreadySelling):
            _close(db, losing_position)
        _record(db, losing_position)
    position, sells, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.CLOSED and (len(sells), len(trades)) == (1, 1)


def test_the_holdings_sync_leaves_a_position_that_is_being_sold(new_session, losing_position):
    with new_session() as db:
        position = db.get(Position, losing_position)
        position.entry_at = datetime.now(UTC) - timedelta(days=3)
        position.exit_in_progress_at = datetime.now(UTC)
        db.commit()
        assert holdings_sync.close_positions_no_longer_held(db, position.strategy, set()) == []
    assert _sales(new_session, losing_position)[0].status == PositionStatus.OPEN


@pytest.mark.parametrize("path, body", [("close", {}), ("manual-close", {"exit_price": 880})])
def test_the_app_says_in_plain_words_that_a_position_is_being_sold(
    client, db_session, monkeypatch, path, body
):
    monkeypatch.setattr(kite_broker, "_token_loaded", False)
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **k: True)
    position = _open(db_session, symbol="TM100API")
    position.exit_in_progress_at = datetime.now(UTC)
    db_session.commit()
    r = client.post(f"/api/v1/portfolio/positions/{position.id}/{path}", json=body, headers=HEADERS)
    assert r.status_code == 409 and "already being sold" in r.json()["detail"]


@pytest.mark.parametrize("seller", [_close, _record], ids=["close", "recorded sale"])
def test_a_paused_sale_that_goes_on_after_the_owner_closed_is_not_booked_again(
    new_session,
    losing_position,
    monkeypatch,
    seller,
):
    def six_minutes_later():
        at = datetime.now(UTC) - timedelta(minutes=6)
        with new_session() as db:
            position = db.get(Position, losing_position)
            position.exit_in_progress_at = at
            sale = select(Order).where(
                Order.position_id == losing_position, Order.transaction_type == TransactionType.SELL
            )
            db.scalars(sale).one().placed_at = at
            db.commit()
            seller(db, losing_position)

    _during_first_sale(monkeypatch, six_minutes_later)
    _run(new_session, _check, losing_position)
    position, sells, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.CLOSED and len(trades) == 1
    assert position.exit_reason == ExitReason.MANUAL
    paused = min(sells, key=lambda order: order.id)
    assert paused.status == OrderStatus.CANCELLED and paused.filled_quantity == 0


def test_a_scan_exit_that_skipped_a_position_is_tried_again(new_session, losing_position):
    """Two positions in one stock. One is being sold when the scan says exit: it is tried again."""
    with new_session() as db:
        first = db.get(Position, losing_position)
        second = Position(
            strategy_id=first.strategy_id,
            instrument_id=first.instrument_id,
            mode=first.mode,
            quantity=5,
            initial_quantity=5,
            entry_price=1000.0,
            total_charges=0.0,
            entry_at=first.entry_at,
            status=PositionStatus.OPEN,
        )
        db.add(second)
        first.exit_in_progress_at = datetime.now(UTC)
        db.commit()
        other, stock = second.id, first.instrument_id
    try:
        _run(new_session, _signal, losing_position)
        assert _sales(new_session, other)[0].status == PositionStatus.CLOSED
        with new_session() as db:
            signal = db.scalars(
                select(Signal).where(Signal.instrument_id == stock, Signal.signal_type == SignalType.EXIT)
            ).one()
            assert not signal.was_executed
            db.get(Position, losing_position).exit_in_progress_at = None
            db.commit()
        _run(new_session, _signal, losing_position)
        position, _, trades = _sales(new_session, losing_position)
        assert position.status == PositionStatus.CLOSED and len(trades) == 1
    finally:
        with new_session() as db:
            db.execute(delete(Trade).where(Trade.position_id == other))
            db.execute(delete(Order).where(Order.position_id == other))
            db.execute(delete(Position).where(Position.id == other))
            db.commit()


# ------------------------------------------ real money (a stand-in for Zerodha) --


@pytest.fixture
def real_holding(new_session, losing_position, ready):
    """The same position as one of the owner's own shares in My Holdings."""
    with new_session() as db:
        position = db.get(Position, losing_position)
        position.mode = position.strategy.mode = "live"
        position.strategy.name = "real_trading"
        position.strategy.execution_mode = "advisory"
        db.commit()
    return losing_position


def test_a_sale_recorded_while_a_real_sell_is_checked_is_refused(
    new_session, real_holding, ready, monkeypatch
):
    sent, refused = ready[0], []

    def owned(symbol, db):  # the slow question to Zerodha, before the order is written
        with new_session() as other:
            other.execute(text("SET lock_timeout = '5s'"))  # fail instead of waiting for this same thread
            try:
                _record(other, real_holding)
            except execution.AlreadySelling as exc:
                refused.append(str(exc))
            finally:
                other.rollback()
                other.execute(text("RESET lock_timeout"))
                other.commit()
        return 1_000

    monkeypatch.setattr(kite_broker, "owned_quantity", owned)
    with new_session() as db:
        real_orders.sell(db, db.get(Position, real_holding), None)
    _run(new_session, _record, real_holding)  # still waiting at Zerodha
    position, sells, trades = _sales(new_session, real_holding)
    assert (len(sent), len(sells), len(refused), trades) == (1, 1, 1, [])
    assert position.status == PositionStatus.OPEN


def test_a_real_sell_is_not_sent_while_the_sale_is_being_recorded(new_session, real_holding, ready):
    with new_session() as db:
        db.get(Position, real_holding).exit_in_progress_at = datetime.now(UTC)
        db.commit()
        with pytest.raises(real_orders.RealOrderRefused, match="already being sold"):
            real_orders.sell(db, db.get(Position, real_holding), None)
    assert ready[0] == [] and _sales(new_session, real_holding)[1] == []


def test_a_real_sell_with_an_old_copy_of_a_sold_holding_is_not_sent(new_session, real_holding, ready):
    with new_session() as db:
        old_copy = db.get(Position, real_holding)
        db.commit()
        _run(new_session, _record, real_holding)
        assert old_copy.status == PositionStatus.OPEN
        with pytest.raises(real_orders.RealOrderRefused, match="already closed"):
            real_orders.sell(db, old_copy, None)
    assert ready[0] == []


@pytest.mark.parametrize("problem", ["not owned", "not sent"])
def test_a_real_sell_that_was_not_sent_gives_the_holding_back(
    new_session, real_holding, ready, monkeypatch, problem
):
    def broken(request, db):
        raise RuntimeError("made up")

    ready[1]["owned"] = 0 if problem == "not owned" else 1_000
    monkeypatch.setattr(kite_broker, "place_order", broken)
    with new_session() as db, pytest.raises((real_orders.RealOrderRefused, RuntimeError)):
        real_orders.sell(db, db.get(Position, real_holding), None)
    assert _sales(new_session, real_holding)[0].exit_in_progress_at is None


class _Zerodha:
    def __init__(self, filled):
        self.filled = filled

    def get_order_status(self, broker_order_id, db):
        return OrderResult(
            broker_order_id=broker_order_id,
            status=OrderStatus.COMPLETE,
            filled_quantity=self.filled,
            average_price=1060.0,
        )


def _waiting_sale(new_session, pid, quantity, placed_at=None):
    with new_session() as db:
        position = db.get(Position, pid)
        db.add(
            Order(
                strategy_id=position.strategy_id,
                position_id=pid,
                instrument_id=position.instrument_id,
                mode="live",
                transaction_type=TransactionType.SELL,
                quantity=quantity,
                status=OrderStatus.PENDING,
                broker_order_id="TM100",
                placed_at=placed_at or datetime.now(UTC),
            )
        )
        db.commit()


def _book_fills(db, orders, filled):
    counts = {"checked": 0, "filled": 0, "failed": 0, "unchanged": 0}
    execution._reconcile_orders(db, _Zerodha(filled), orders, counts)
    db.commit()
    return counts


def _old_orders(db, pid):
    """The waiting orders as a second reader sees them, with its own old copy of the position."""
    waiting = select(Order).where(Order.position_id == pid, Order.status == OrderStatus.PENDING)
    old = (db.get(Position, pid), db.scalars(waiting).all())
    db.commit()
    return old


def test_two_order_checks_book_one_fill_once(new_session, real_holding):
    """The every-minute job and the order-sync endpoint both read the order while it was waiting."""
    _waiting_sale(new_session, real_holding, 10)
    with new_session() as job, new_session() as endpoint:
        _kept, orders = _old_orders(endpoint, real_holding)
        assert _book_fills(job, _old_orders(job, real_holding)[1], 10)["filled"] == 1
        assert _book_fills(endpoint, orders, 10)["unchanged"] == 1
    position, _, trades = _sales(new_session, real_holding)
    assert (position.status, position.quantity, len(trades)) == (PositionStatus.OPEN, 10, 1)


def test_two_order_checks_at_the_same_moment_book_one_fill_once(new_session, real_holding):
    _waiting_sale(new_session, real_holding, 10)
    ready_, errors = threading.Barrier(2, timeout=20), []

    def check():
        try:
            with new_session() as db:
                _kept, orders = _old_orders(db, real_holding)
                ready_.wait()
                _book_fills(db, orders, 10)
        except Exception as exc:  # noqa: BLE001 - shown by the assert below
            errors.append(repr(exc))

    threads = [threading.Thread(target=check) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == [] and not any(t.is_alive() for t in threads)
    position, _, trades = _sales(new_session, real_holding)
    assert (position.quantity, len(trades)) == (10, 1)


def test_a_fill_is_not_booked_on_a_position_closed_since_it_was_read(new_session, real_holding):
    _waiting_sale(new_session, real_holding, 20)
    with new_session() as db:
        _kept, orders = _old_orders(db, real_holding)
        with new_session() as other:
            position = other.get(Position, real_holding)
            position.status = PositionStatus.CLOSED
            other.commit()
        _book_fills(db, orders, 20)
    assert _sales(new_session, real_holding)[2] == []


def test_a_real_sell_and_a_buy_of_the_same_stock_wait_for_each_other(
    new_session, real_holding, ready, monkeypatch
):
    locked = []

    def owned(symbol, db):
        with new_session() as buyer:  # what the buy does first (_lock_strategy), without waiting
            strategy = select(Strategy.id).where(Strategy.name == "real_trading").with_for_update(nowait=True)
            with pytest.raises(OperationalError):
                buyer.execute(strategy)
            locked.append(True)
        return 1_000

    monkeypatch.setattr(kite_broker, "owned_quantity", owned)
    with new_session() as db:
        real_orders.sell(db, db.get(Position, real_holding), None)
    assert locked == [True]


def _when_told(monkeypatch, word, action):
    """Run `action` once, while the message containing `word` is being sent."""
    done = []

    def send(message, *a, **k):
        if word in message and not done:
            done.append(True)
            action()
        return True

    monkeypatch.setattr(execution.notifier, "send_sync", send)
    return done


def _claim(new_session, pid):
    with new_session() as db:
        assert execution._claim_exit(db, db.get(Position, pid))


def test_a_seller_that_finishes_late_leaves_the_next_sellers_claim(
    new_session, real_holding, ready, monkeypatch
):
    """The first real sell is booked, and a second seller has claimed the rest, before it returns."""

    def meanwhile():
        with new_session() as job:
            _book_fills(job, _old_orders(job, real_holding)[1], 10)
        _claim(new_session, real_holding)

    done = _when_told(monkeypatch, "Real SELL sent", meanwhile)
    with new_session() as db:
        real_orders.sell(db, db.get(Position, real_holding), 10)
    position, _, trades = _sales(new_session, real_holding)
    assert (done, position.quantity, len(trades)) == ([True], 10, 1)
    assert position.exit_in_progress_at is not None


def test_booking_a_part_sale_leaves_the_next_sellers_claim(new_session, real_holding, monkeypatch):
    _waiting_sale(new_session, real_holding, 10)
    with new_session() as db:  # the claim of the sale being booked ran out while it waited
        db.get(Position, real_holding).exit_in_progress_at = datetime.now(UTC) - timedelta(minutes=6)
        db.commit()
    done = _when_told(monkeypatch, "", lambda: _claim(new_session, real_holding))
    with new_session() as job:
        _book_fills(job, _old_orders(job, real_holding)[1], 10)
    assert done and _sales(new_session, real_holding)[0].exit_in_progress_at is not None


def test_a_sale_can_be_recorded_over_an_order_left_waiting_since_yesterday(new_session, real_holding, ready):
    """Zerodha never confirmed it. The owner may record the sale, but the app never sells the shares again."""
    _waiting_sale(new_session, real_holding, 20, placed_at=datetime.now(UTC) - timedelta(days=1))
    with new_session() as db:
        with pytest.raises(real_orders.RealOrderRefused):
            real_orders.sell(db, db.get(Position, real_holding), None)
        with pytest.raises(execution.AlreadySelling):
            _close(db, real_holding)
        _record(db, real_holding)
        # A late answer from Zerodha does not book it again.
        _book_fills(db, _old_orders(db, real_holding)[1], 20)
    position, _, trades = _sales(new_session, real_holding)
    assert ready[0] == [] and position.status == PositionStatus.CLOSED and len(trades) == 1


def test_a_sale_is_not_recorded_over_an_order_waiting_since_today(new_session, real_holding):
    _waiting_sale(new_session, real_holding, 20)
    with new_session() as db, pytest.raises(execution.AlreadySelling):
        _record(db, real_holding)
    assert _sales(new_session, real_holding)[2] == []


def test_shares_bought_during_a_sale_stay_open(new_session, losing_position, monkeypatch):
    def buy_ten_more():
        with new_session() as db:
            position = db.get(Position, losing_position)
            position.quantity = position.initial_quantity = 30
            db.commit()

    _during_first_sale(monkeypatch, buy_ten_more)
    _run(new_session, _check, losing_position)
    position, sells, trades = _sales(new_session, losing_position)
    assert ([s.quantity for s in sells], [t.quantity for t in trades]) == ([20], [20])
    assert (position.status, position.quantity) == (PositionStatus.OPEN, 10)


def _somebody_waits_for(new_session, db):
    """True once the database itself reports another connection waiting for a lock that `db` holds."""
    pid = db.scalar(text("SELECT pg_backend_pid()"))
    waiting = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    end = time.monotonic() + 10
    with new_session() as other:
        while time.monotonic() < end:
            if other.scalar(waiting, {"pid": pid}):
                return True
            other.commit()
            time.sleep(0.05)
    return False


@pytest.mark.parametrize("first", ["recorded sale", "confirmation"])
def test_a_recorded_sale_and_its_confirmation_at_the_same_moment_are_booked_once(
    new_session, real_holding, monkeypatch, first
):
    """Yesterday's order. Both have passed every earlier check when the first one starts to book. It goes on
    only when the database shows the other waiting for it, so no timing is left to chance."""
    _waiting_sale(new_session, real_holding, 20, placed_at=datetime.now(UTC) - timedelta(days=1))
    finalize, claim = execution._finalize_close_position, execution._claim_or_refuse
    booking, waited, errors = threading.Event(), [], []

    def confirm():
        try:
            with new_session() as job:
                _book_fills(job, _old_orders(job, real_holding)[1], 20)
        except Exception as exc:  # noqa: BLE001 - shown by the assert below
            errors.append(repr(exc))

    confirmation = threading.Thread(target=confirm)

    def claim_then_let_the_confirmation_in(*a, **k):
        result = claim(*a, **k)
        if first == "confirmation":
            confirmation.start()
            assert booking.wait(20)
        return result

    def book(db, *a, **k):
        if not booking.is_set():
            booking.set()
            if first == "recorded sale":
                confirmation.start()
            waited.append(_somebody_waits_for(new_session, db))
        return finalize(db, *a, **k)

    monkeypatch.setattr(execution, "_claim_or_refuse", claim_then_let_the_confirmation_in)
    monkeypatch.setattr(execution, "_finalize_close_position", book)
    _run(new_session, _record, real_holding)
    confirmation.join(30)
    assert errors == [] and not confirmation.is_alive()
    position, _, trades = _sales(new_session, real_holding)
    assert [t.quantity for t in trades] == [20]
    assert waited == [True] and position.status == PositionStatus.CLOSED
