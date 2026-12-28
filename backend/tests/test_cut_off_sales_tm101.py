"""TM-101 (#1234): a sale stopped half way by a restart ends as one sale and one trade, with the position
protected and the owner told once.

"Killed" is an error nothing in the app catches, raised at the exact step; its connection is then thrown away,
as when the process ends. The restart is the real job the worker runs first. Made-up stock, no Kite.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

import test_sell_once_tm100 as tm100
from swing_trade_ml.brokers.paper import PaperBroker
from swing_trade_ml.core.enums import ExitReason, OrderStatus, PositionStatus, TransactionType
from swing_trade_ml.db.models.market import Quote
from swing_trade_ml.db.models.trading import Order, Position
from swing_trade_ml.services import execution, ingestion, unfinished_sales
from swing_trade_ml.workers import jobs

new_session = tm100.new_session
losing_position = tm100.losing_position  # the fixture: 20 shares, price 880, stop 900
_sales = tm100._sales


class Killed(BaseException):
    """The process ends here."""


def _killed(*_a, **_k):
    raise Killed


STEPS = {
    "before the order is saved": (execution, "close_position"),
    "before the broker answers": (PaperBroker, "place_order"),
    "before the position is closed": (execution, "_finalize_close_position"),
}


@pytest.fixture
def told(monkeypatch, losing_position):
    """Every message sent to the owner. The market is open."""
    messages = []
    monkeypatch.setattr(execution.notifier, "send_sync", lambda text, *a, **k: messages.append(text) or True)
    monkeypatch.setattr(ingestion, "is_market_open", lambda *a, **k: True)
    return messages


def _cut_off(new_session, monkeypatch, step, seller=tm100._check, pid=None):
    with monkeypatch.context() as m, new_session() as db:
        m.setattr(*STEPS[step], _killed)
        with pytest.raises(Killed):
            seller(db, pid)


def _minutes_later(new_session, pid, minutes=6):
    by = timedelta(minutes=minutes)
    with new_session() as db:
        db.get(Position, pid).exit_in_progress_at -= by
        for order in db.scalars(select(Order).where(Order.position_id == pid)):
            order.placed_at -= by
        db.commit()


def _price(new_session, pid, price):
    with new_session() as db:
        stock = db.get(Position, pid).instrument_id
        db.scalars(select(Quote).where(Quote.instrument_id == stock)).one().last_price = price
        db.commit()


@pytest.mark.parametrize("step", STEPS)
def test_a_sale_cut_off_at_any_step_ends_as_one_sale_after_a_restart(
    new_session, losing_position, told, monkeypatch, step
):
    _cut_off(new_session, monkeypatch, step, pid=losing_position)
    _minutes_later(new_session, losing_position)
    jobs.job_check_exits()
    position, sells, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.CLOSED and position.exit_in_progress_at is None
    assert [t.quantity for t in trades] == [20]
    assert [s.status for s in sells].count(OrderStatus.COMPLETE) == 1
    assert all(s.status in (OrderStatus.COMPLETE, OrderStatus.REJECTED) for s in sells)

    messages = len(told)
    jobs.job_check_exits()  # running it again changes nothing
    again, sells_again, trades_again = _sales(new_session, losing_position)
    assert (len(sells_again), len(trades_again), len(told)) == (len(sells), len(trades), messages)
    assert again.realized_pnl == position.realized_pnl


def test_a_filled_sale_is_booked_at_its_saved_price_without_a_second_order(
    new_session, losing_position, told, monkeypatch
):
    _cut_off(new_session, monkeypatch, "before the position is closed", pid=losing_position)
    _minutes_later(new_session, losing_position)
    _price(new_session, losing_position, 700)
    jobs.job_check_exits()
    position, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), len(trades)) == (1, 1)
    assert trades[0].exit_price == sells[0].average_price and trades[0].exit_price > 870
    assert trades[0].exit_at == sells[0].placed_at == sells[0].filled_at
    assert position.exit_reason == ExitReason.STOP_LOSS_HIT
    assert len(told) == 1


def test_an_order_that_never_filled_is_marked_failed_and_the_position_is_protected_again(
    new_session, losing_position, told, monkeypatch
):
    _cut_off(new_session, monkeypatch, "before the broker answers", pid=losing_position)
    _minutes_later(new_session, losing_position)
    _price(new_session, losing_position, 1000)  # above the stop: nothing to sell now
    jobs.job_check_exits()
    position, sells, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.OPEN and trades == []
    assert [s.status for s in sells] == [OrderStatus.REJECTED] and "cut off" in sells[0].status_message
    assert len(told) == 1 and "TM086TWICE" in told[0]
    _price(new_session, losing_position, 880)
    jobs.job_check_exits()
    assert _sales(new_session, losing_position)[0].status == PositionStatus.CLOSED


def test_a_half_sale_that_was_filled_is_booked_as_a_half_sale(
    new_session, losing_position, told, monkeypatch
):
    with new_session() as db:
        db.get(Position, losing_position).strategy.params = {
            "scale_out_at_pct": 0.05,
            "scale_out_fraction": 0.5,
        }
        db.commit()
    _price(new_session, losing_position, 1060)
    with monkeypatch.context() as m, new_session() as db:
        m.setattr(execution, "_finalize_partial_close", _killed)
        with pytest.raises(Killed):
            execution.check_exits(db)
    _minutes_later(new_session, losing_position)
    jobs.job_check_exits()
    jobs.job_check_exits()
    position, sells, trades = _sales(new_session, losing_position)
    assert (position.status, position.quantity) == (PositionStatus.OPEN, 10)
    assert (len(sells), [t.quantity for t in trades]) == (1, [10])
    assert position.scaled_out_at is not None and len(told) == 1


@pytest.mark.parametrize("step", ["before the broker answers", "before the position is closed"])
def test_a_sale_of_the_last_minutes_is_left_alone(new_session, losing_position, told, monkeypatch, step):
    """Another process may still be busy with it."""
    _cut_off(new_session, monkeypatch, step, pid=losing_position)
    jobs.job_check_exits()
    position, sells, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.OPEN and (len(sells), trades, told) == (1, [], [])


@pytest.mark.parametrize(
    "seller", [tm100._check, tm100._close, tm100._record], ids=["check", "close", "record"]
)
def test_a_filled_sale_that_is_not_booked_yet_is_never_sold_again(
    new_session, losing_position, told, monkeypatch, seller
):
    """Its claim has run out, and the repair has not run yet."""
    _cut_off(new_session, monkeypatch, "before the position is closed", pid=losing_position)
    _minutes_later(new_session, losing_position)
    tm100._run(new_session, seller, losing_position)
    _, sells, trades = _sales(new_session, losing_position)
    assert (len(sells), trades) == (1, [])


def test_a_sale_that_goes_on_after_it_was_given_up_is_not_booked(
    new_session, losing_position, told, monkeypatch
):
    """Not dead, only very slow: the order was marked failed meanwhile."""

    def meanwhile():
        _minutes_later(new_session, losing_position)
        _price(new_session, losing_position, 1000)
        jobs.job_check_exits()

    tm100._during_first_sale(monkeypatch, meanwhile)
    tm100._run(new_session, tm100._check, losing_position)
    position, sells, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.OPEN and trades == []
    assert [s.status for s in sells] == [OrderStatus.REJECTED]


@pytest.mark.parametrize("half", [False, True], ids=["whole", "half"])
def test_a_filled_sale_that_goes_on_after_it_was_booked_is_not_booked_again(
    new_session, losing_position, told, monkeypatch, half
):
    if half:
        with new_session() as db:
            db.get(Position, losing_position).strategy.params = {
                "scale_out_at_pct": 0.05,
                "scale_out_fraction": 0.5,
            }
            db.commit()
        _price(new_session, losing_position, 1060)
    real, seen = execution._book_sale_lock, []

    def lock(db, order, position):
        if not seen:
            seen.append(True)
            _minutes_later(new_session, losing_position)
            jobs.job_check_exits()
        return real(db, order, position)

    monkeypatch.setattr(execution, "_book_sale_lock", lock)
    tm100._run(new_session, tm100._check, losing_position)
    _, sells, trades = _sales(new_session, losing_position)
    assert seen and (len(sells), [t.quantity for t in trades]) == (1, [10 if half else 20])
    assert sells[0].status == OrderStatus.COMPLETE


# ------------------------------------------------------------------------ real money --


def test_a_real_order_is_never_sold_again_and_the_owner_is_told_once(new_session, losing_position, told):
    with new_session() as db:
        position = db.get(Position, losing_position)
        position.mode = position.strategy.mode = "live"
        db.commit()
    tm100._lost_order(new_session, losing_position, minutes=6, mode="live")
    for _ in range(3):
        jobs.job_check_exits()
    position, sells, trades = _sales(new_session, losing_position)
    assert position.status == PositionStatus.OPEN and trades == []
    assert [s.status for s in sells] == [OrderStatus.PENDING]  # nothing is guessed
    about = [m for m in told if "Zerodha" in m and "TM086TWICE" in m]
    assert len(about) == 1 and "Record sale" in about[0]


def test_the_owner_is_told_again_only_when_the_message_did_not_arrive(
    new_session, losing_position, told, monkeypatch
):
    tm100._lost_order(new_session, losing_position, minutes=6, mode="live")
    tries = []
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **k: tries.append(1) and False)
    monkeypatch.setattr(execution.notifier, "can_deliver", lambda *a, **k: True)
    with new_session() as db:
        unfinished_sales.finish(db)
        unfinished_sales.finish(db)
    assert len(tries) == 1  # not one a minute
    execution._ALERT_ATTEMPTS.clear()
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **k: tries.append(1) or True)
    with new_session() as db:
        unfinished_sales.finish(db)
        execution._ALERT_ATTEMPTS.clear()
        unfinished_sales.finish(db)
    assert len(tries) == 2


# ------------------------------------------------------------------------------ the job --


def test_a_failing_repair_never_stops_the_stop_loss_check(new_session, losing_position, told, monkeypatch):
    def broken(db):
        raise RuntimeError("made up")

    monkeypatch.setattr(unfinished_sales, "finish", broken)
    jobs.job_check_exits()
    assert _sales(new_session, losing_position)[0].status == PositionStatus.CLOSED


def test_one_broken_sale_does_not_stop_the_repair_of_others(new_session, losing_position, told, monkeypatch):
    tm100._lost_order(new_session, losing_position, minutes=8)
    tm100._lost_order(new_session, losing_position, minutes=7)
    real, calls = unfinished_sales._settle, []

    def settle(db, order_id):
        calls.append(order_id)
        if len(calls) == 1:
            raise RuntimeError("made up")
        return real(db, order_id)

    monkeypatch.setattr(unfinished_sales, "_settle", settle)
    with new_session() as db:
        unfinished_sales.finish(db)
    sells = select(Order.status).where(
        Order.position_id == losing_position, Order.transaction_type == TransactionType.SELL
    )
    with new_session() as db:
        assert sorted(db.scalars(sells)) == [OrderStatus.PENDING, OrderStatus.REJECTED]


def test_the_repair_also_runs_while_the_market_is_closed(new_session, losing_position, told, monkeypatch):
    monkeypatch.setattr(ingestion, "is_market_open", lambda *a, **k: False)
    _cut_off(new_session, monkeypatch, "before the position is closed", pid=losing_position)
    _minutes_later(new_session, losing_position)
    jobs.job_check_exits()
    assert len(_sales(new_session, losing_position)[2]) == 1
    assert len(_sales(new_session, losing_position)[1]) == 1
