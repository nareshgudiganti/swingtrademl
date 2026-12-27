"""TM-086: two stop-loss checks at the same moment must sell a position once. Two real database connections, so
the row lock is really used. Full sales by the check only: a manual sale does not take the claim."""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from swing_trade_ml.brokers.kite import kite_broker
from swing_trade_ml.brokers.paper import paper_broker
from swing_trade_ml.core.enums import ExitReason, PositionStatus, TransactionType
from swing_trade_ml.db.models.market import Instrument, Quote
from swing_trade_ml.db.models.trading import Order, Position, Signal, Strategy, Trade
from swing_trade_ml.services import execution
from test_broker_stop_groundwork import _open

SYMBOL = "TM086TWICE"


@pytest.fixture
def losing_position(db_engine, monkeypatch):
    """A committed paper position whose price is now below its stop. Removed again afterwards."""
    monkeypatch.setattr(kite_broker, "_token_loaded", False)
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **k: True)
    with Session(db_engine, expire_on_commit=False) as db:
        position = _open(db, symbol=SYMBOL)
        db.execute(
            select(Quote).where(Quote.instrument_id == position.instrument_id)
        ).scalar_one().last_price = 880
        db.commit()
        ids = (position.id, position.instrument_id, position.strategy_id)
    yield ids[0]
    with Session(db_engine) as db:
        db.execute(delete(Trade).where(Trade.position_id == ids[0]))
        db.execute(delete(Order).where(Order.instrument_id == ids[1]))
        db.execute(delete(Position).where(Position.id == ids[0]))
        db.execute(delete(Signal).where(Signal.instrument_id == ids[1]))
        db.execute(delete(Quote).where(Quote.instrument_id == ids[1]))
        db.execute(delete(Strategy).where(Strategy.id == ids[2]))
        db.execute(delete(Instrument).where(Instrument.id == ids[1]))
        db.commit()


def test_two_checks_at_the_same_moment_sell_once(db_engine, losing_position, monkeypatch):
    together, errors = threading.Barrier(2, timeout=20), []
    real_ltp = paper_broker.get_ltp

    def ltp(keys, db):  # both checks have read the open position before either may sell it
        prices = real_ltp(keys, db)
        together.wait()
        return prices

    monkeypatch.setattr(paper_broker, "get_ltp", ltp)

    def check():
        try:
            with Session(db_engine, expire_on_commit=False) as db:
                execution.check_exits(db)
        except Exception as exc:  # noqa: BLE001 - shown by the assert below
            errors.append(repr(exc))

    threads = [threading.Thread(target=check) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == [] and not any(t.is_alive() for t in threads)

    with Session(db_engine) as db:
        position = db.get(Position, losing_position)
        assert position.status == PositionStatus.CLOSED
        assert position.exit_reason == ExitReason.STOP_LOSS_HIT
        sells = select(func.count(Order.id)).where(
            Order.position_id == losing_position, Order.transaction_type == TransactionType.SELL
        )
        trades = select(func.count(Trade.id)).where(Trade.position_id == losing_position)
        assert (db.scalar(sells), db.scalar(trades)) == (1, 1)
