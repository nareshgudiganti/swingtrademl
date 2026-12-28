"""TM-100 (#1233): a position is sold, or recorded as sold, once, whoever asks and in whatever order.

Each seller has its own database connection. "Late": the second seller starts after the first claimed the
position and before its sale is saved. "Stale": it read the position as open before the first one finished.
Paper mode, made-up stock, no Kite.
"""

from __future__ import annotations

import contextlib
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

import test_exit_check_concurrency
from swing_trade_ml.brokers.base import OrderResult
from swing_trade_ml.brokers.kite import kite_broker
from swing_trade_ml.brokers.paper import paper_broker
from swing_trade_ml.core.enums import (
    ExitReason,
    OrderStatus,
    PositionStatus,
    SignalType,
    TransactionType,
)
from swing_trade_ml.db.models.market import Instrument, Quote
from swing_trade_ml.db.models.trading import Order, Position, Strategy, Trade
from swing_trade_ml.services import execution, holdings_sync
from swing_trade_ml.strategies.base import SignalDecision
from test_broker_stop_groundwork import _open

losing_position = test_exit_check_concurrency.losing_position  # the fixture: price 880, stop 900
HEADERS = {"X-API-Key": "test-api-key"}


@pytest.fixture
def new_session(db_engine):
    return lambda: Session(db_engine, expire_on_commit=False)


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
    real, started = paper_broker.place_order, []

    def place_order(request, db):
        if not started:
            started.append(True)
            action()
        return real(request, db)

    monkeypatch.setattr(paper_broker, "place_order", place_order)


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
        assert db.get(Position, losing_position).status == PositionStatus.OPEN
        db.commit()
        _run(new_session, _check, losing_position)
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
    real_ltp, started = paper_broker.get_ltp, []

    def get_ltp(keys, db):
        prices = real_ltp(keys, db)
        if not started:
            started.append(True)
            _run(new_session, _check, losing_position)
        return prices

    monkeypatch.setattr(paper_broker, "get_ltp", get_ltp)
    _run(new_session, _check, losing_position)
    position, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), len(trades), position.quantity) == (1, 1, 10)
    assert position.status == PositionStatus.OPEN and position.exit_in_progress_at is None


def test_a_refused_order_gives_the_position_back_to_the_next_check(
    new_session,
    losing_position,
    monkeypatch,
):
    real = paper_broker.place_order
    refused = OrderResult(broker_order_id="X", status=OrderStatus.REJECTED, message="made up")
    monkeypatch.setattr(paper_broker, "place_order", lambda request, db: refused)
    _run(new_session, _close, losing_position)
    monkeypatch.setattr(paper_broker, "place_order", real)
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
