"""TM-101 (#1234): a sale stopped half way by a restart ends as one sale and one trade, with the position
protected and the owner told once.

"Killed" is an error nothing in the app catches, raised at the exact step; its connection is then thrown away,
as when the process ends. The restart is the real job the worker runs first. Made-up stock, no Kite.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

import test_sell_once_tm100 as tm100
from swing_trade_ml.brokers.paper import PaperBroker
from swing_trade_ml.core.enums import ExitReason, OrderStatus, PositionStatus, TransactionType
from swing_trade_ml.db.models.market import Quote
from swing_trade_ml.db.models.trading import Order, Position, Strategy
from swing_trade_ml.services import execution, ingestion, real_orders, unfinished_sales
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
    assert len(about) == 1


def test_the_owner_is_told_again_only_when_the_message_did_not_arrive(
    new_session, losing_position, told, monkeypatch
):
    tm100._lost_order(new_session, losing_position, minutes=6, mode="live")
    tries = []
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **k: tries.append(1) and False)
    monkeypatch.setattr(execution.notifier, "can_deliver", lambda *a, **k: True)
    with new_session() as db:
        unfinished_sales.tell(db, unfinished_sales.finish(db))
        unfinished_sales.tell(db, unfinished_sales.finish(db))
    assert len(tries) == 1  # not one a minute
    execution._ALERT_ATTEMPTS.clear()
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **k: tries.append(1) or True)
    with new_session() as db:
        unfinished_sales.tell(db, unfinished_sales.finish(db))
        execution._ALERT_ATTEMPTS.clear()
        unfinished_sales.tell(db, unfinished_sales.finish(db))
    assert len(tries) == 2


# ------------------------------------------------------------------------------ the job --


def test_a_failing_repair_never_stops_the_stop_loss_check(new_session, losing_position, told, monkeypatch):
    def broken(db):
        raise RuntimeError("made up")

    monkeypatch.setattr(unfinished_sales, "finish", broken)
    status_when_reported = []
    monkeypatch.setattr(
        jobs,
        "_report_error",
        lambda *a: status_when_reported.append(_sales(new_session, losing_position)[0].status),
    )
    jobs.job_check_exits()
    assert status_when_reported == [PositionStatus.CLOSED]  # sold first, reported after


def test_one_broken_sale_does_not_stop_the_repair_of_others(new_session, losing_position, told, monkeypatch):
    tm100._lost_order(new_session, losing_position, minutes=8)
    tm100._lost_order(new_session, losing_position, minutes=7)
    real, calls = unfinished_sales._settle, []

    def settle(db, order_id, messages):
        calls.append(order_id)
        if len(calls) == 1:
            raise RuntimeError("made up")
        return real(db, order_id, messages)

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


# ---------------------------------------------------- the three findings of the Codex audit --


def _scale_out(new_session, pid):
    """The next check sells half of the shares."""
    with new_session() as db:
        db.get(Position, pid).strategy.params = {"scale_out_at_pct": 0.05, "scale_out_fraction": 0.5}
        db.commit()
    _price(new_session, pid, 1060)


@pytest.mark.parametrize("model", [Order, Position, Strategy], ids=["order", "position", "strategy"])
def test_the_repair_does_not_wait_for_a_locked_row(new_session, losing_position, told, monkeypatch, model):
    """It runs before the stop-loss check of every stock. The locked sale is finished by a later run."""
    _cut_off(new_session, monkeypatch, "before the position is closed", pid=losing_position)
    _minutes_later(new_session, losing_position)
    position, sells, _ = _sales(new_session, losing_position)
    row = {Order: sells[0].id, Position: position.id, Strategy: position.strategy_id}[model]

    def repair():
        with new_session() as db:
            unfinished_sales.finish(db)

    thread = threading.Thread(target=repair)
    with new_session() as holder:
        holder.execute(select(model.id).where(model.id == row).with_for_update())
        thread.start()
        thread.join(5)
        waited = thread.is_alive()
        holder.rollback()
    thread.join(20)
    assert not waited and _sales(new_session, losing_position)[2] == []

    repair()
    assert len(_sales(new_session, losing_position)[2]) == 1


@pytest.mark.parametrize("kind", ["booked", "given up", "real money"])
def test_the_stop_loss_check_does_not_wait_for_the_messages_of_the_repair(
    new_session, losing_position, monkeypatch, told, kind
):
    if kind == "real money":
        tm100._lost_order(new_session, losing_position, minutes=6, mode="live")
    else:
        step = "before the position is closed" if kind == "booked" else "before the broker answers"
        _cut_off(new_session, monkeypatch, step, pid=losing_position)
        _minutes_later(new_session, losing_position)
    _price(new_session, losing_position, 1000)  # above the stop: the check itself sends nothing
    happened, check = [], execution.check_exits
    monkeypatch.setattr(execution, "check_exits", lambda db: happened.append("check") or check(db))
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **k: happened.append("message") or True)
    jobs.job_check_exits()
    assert happened == ["check", "message"]


def test_the_messages_are_sent_when_the_check_fails_or_the_market_is_closed(
    new_session, losing_position, told, monkeypatch
):
    def broken(db):
        raise RuntimeError("made up")

    monkeypatch.setattr(execution, "check_exits", broken)
    for market_open in (True, False):
        tm100._lost_order(new_session, losing_position, minutes=6)
        monkeypatch.setattr(ingestion, "is_market_open", lambda *a, is_open=market_open, **k: is_open)
        told.clear()
        jobs.job_check_exits()
        assert len([m for m in told if "did not finish" in m]) == 1


def test_no_message_says_still_protected_about_shares_the_check_has_just_sold(
    new_session, losing_position, told, monkeypatch
):
    _cut_off(new_session, monkeypatch, "before the broker answers", pid=losing_position)
    _minutes_later(new_session, losing_position)
    jobs.job_check_exits()
    assert _sales(new_session, losing_position)[0].status == PositionStatus.CLOSED
    assert len(told) == 1 and "did not finish" not in told[0]


@pytest.mark.parametrize("newer", [True, False], ids=["another seller's", "its own"])
def test_booking_an_old_half_sale_clears_only_its_own_claim(
    new_session, losing_position, told, monkeypatch, newer
):
    _scale_out(new_session, losing_position)
    with monkeypatch.context() as m, new_session() as db:
        m.setattr(execution, "_finalize_partial_close", _killed)
        with pytest.raises(Killed):
            execution.check_exits(db)
    _minutes_later(new_session, losing_position)
    claim = datetime.now(UTC)
    if newer:
        with new_session() as db:
            db.get(Position, losing_position).exit_in_progress_at = claim
            db.commit()
    jobs.job_check_exits()
    position, sells, trades = _sales(new_session, losing_position)
    assert (position.quantity, len(sells), [t.quantity for t in trades]) == (10, 1, [10])
    assert position.exit_in_progress_at == (claim if newer else None)


@pytest.mark.parametrize("my_holdings", [True, False], ids=["my holdings", "the bot's own"])
def test_the_real_money_message_never_leads_to_a_second_sale(
    new_session, losing_position, told, monkeypatch, my_holdings
):
    """The first order may still be waiting at Zerodha, and it may be from an earlier day."""
    if my_holdings:
        with new_session() as db:
            name = db.get(Position, losing_position).strategy.name
        monkeypatch.setattr(execution, "REAL_TRADING_STRATEGY_NAME", name)
    tm100._lost_order(new_session, losing_position, minutes=3 * 24 * 60, mode="live")
    jobs.job_check_exits()
    [message] = [m for m in told if "Zerodha" in m]
    placed = _sales(new_session, losing_position)[1][0].placed_at.astimezone(ZoneInfo("Asia/Kolkata"))
    assert f"{placed.day} {placed:%b}" in message and "today" not in message
    assert "still waiting" in message and "do not sell again" in message and "cancel it first" in message
    assert message.index("do not sell again") < message.index("You can sell them")
    # The button exists only on My Holdings, where the app never sells.
    assert ("“I sold this”" in message) == my_holdings
    assert "still works" not in message  # its alert is sent once, and not while exits are switched off
    assert ("the stop-loss is not working" in message) != my_holdings


def test_a_cut_off_real_sale_does_not_switch_off_the_button_that_records_it(new_session, losing_position):
    """My Holdings switches both buttons off for a stock listed as waiting. A second sale is still refused."""
    for minutes, listed in ((1, 1), (6, 0)):
        with new_session() as db:
            for order in db.scalars(select(Order).where(Order.position_id == losing_position)):
                db.delete(order)
            db.commit()
        tm100._lost_order(new_session, losing_position, minutes=minutes, mode="live")
        with new_session() as db:
            position = db.get(Position, losing_position)
            assert len(real_orders.status(db, position.strategy)["waiting"]) == listed
            assert real_orders._waiting(db, position.strategy_id, position.instrument_id)


# ------------------------------------------------------ the three findings on that repair --


@pytest.mark.parametrize("sold", [5, 20], ids=["part", "all"])
def test_the_message_does_not_lead_to_recording_shares_that_are_still_held(
    new_session, losing_position, told, monkeypatch, sold
):
    """“I sold this” records the whole holding of 20 as sold, whatever the cut-off order was for."""
    tm100._lost_order(new_session, losing_position, minutes=6, mode="live")
    with new_session() as db:
        monkeypatch.setattr(
            execution, "REAL_TRADING_STRATEGY_NAME", db.get(Position, losing_position).strategy.name
        )
        sale = select(Order).where(
            Order.position_id == losing_position, Order.transaction_type == TransactionType.SELL
        )
        db.scalars(sale).one().quantity = sold
        db.commit()
    jobs.job_check_exits()
    [message] = [m for m in told if "Zerodha" in m]
    assert f"the sale of {sold} shares" in message
    assert "only if you hold none of them any more" in message
    assert "records all 20 shares as sold" in message
    assert message.count("I sold this") == 1  # no second, unguarded advice to press it


def test_many_locked_sales_together_do_not_hold_up_the_stop_loss_check(new_session, losing_position, told):
    for _ in range(25):  # 200 ms each would be 5 seconds
        tm100._lost_order(new_session, losing_position, minutes=6)
    with new_session() as holder, new_session() as db:
        holder.execute(select(Order.id).where(Order.position_id == losing_position).with_for_update())
        started = time.monotonic()
        unfinished_sales.finish(db)
        took = time.monotonic() - started
        holder.rollback()
    assert took < 3
    for _ in range(10):
        jobs.job_check_exits()
    _, sells, _ = _sales(new_session, losing_position)
    assert [s.status for s in sells].count(OrderStatus.REJECTED) == 25  # none is forgotten


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_a_run_sends_only_a_few_messages_and_the_next_runs_send_the_rest(
    new_session, losing_position, told, mode
):
    """With Telegram hanging, more would take longer than the minute until the next stop-loss check."""
    for _ in range(5):
        tm100._lost_order(new_session, losing_position, minutes=6, mode=mode)
    _price(new_session, losing_position, 1000)  # above the stop: the check itself sends nothing
    sent = []
    for _ in range(4):
        told.clear()
        jobs.job_check_exits()
        sent.append(len(told))
    assert sent == [2, 2, 1, 0]
