"""#697 final verification of L5 with BRAIN_MULTI_HORIZON off (the default).

L5 writes one `position_policies` row for every new position, switch or no switch. These tests prove that
row changes nothing else: the position, its orders, the signal, the exits and the trades are the same whether
the record is written, skipped, failing, or its table does not exist (older database); that a failed write
leaves the booking whole and the outer transaction usable; that historical rows are never touched; and that
deleting a position deletes its record. Synthetic data only; paper mode.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from swing_trade_ml.brokers.kite import kite_broker
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ExitReason, PositionStatus, SignalType
from swing_trade_ml.db.models.market import Instrument, Quote
from swing_trade_ml.db.models.position_policy import PositionPolicy
from swing_trade_ml.db.models.trading import Order, Position, Signal, Strategy, Trade
from swing_trade_ml.services import execution, position_policy

_TOKEN = iter(range(871_000_000, 871_100_000))
# Columns that legitimately differ between two otherwise identical bookings: ids, clocks, broker references.
_VOLATILE = {
    "id",
    "created_at",
    "updated_at",
    "generated_at",
    "placed_at",
    "filled_at",
    "entry_at",
    "exit_at",
}
_VOLATILE |= {"broker_order_id", "entered_at", "closed_at", "executed_at"}
_IDS = ("strategy_id", "instrument_id", "signal_id", "position_id", "order_id", "symbol", "name")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    assert settings.BRAIN_MULTI_HORIZON is False  # the default under test
    monkeypatch.setattr(kite_broker, "_token_loaded", False)
    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **kw: True)


def _row(obj) -> dict:
    return {
        c.name: getattr(obj, c.name)
        for c in obj.__table__.columns
        if c.name not in _VOLATILE and c.name not in _IDS and not c.name.endswith("_at")
    }


def _book(db, label: str, price: float = 1000.0) -> dict:
    """A full entry through the real path: strategy, quote, signal, order, position."""
    inst = Instrument(
        instrument_token=next(_TOKEN), tradingsymbol=f"VER{label}", exchange="NSE", is_watchlisted=True
    )
    strategy = Strategy(
        name=f"ver_{label}",
        strategy_type="ml_swing",
        mode="paper",
        is_active=True,
        execution_mode="auto",
        params={},
    )
    db.add_all([inst, strategy])
    db.flush()
    db.add(Quote(instrument_id=inst.id, last_price=price, ts=datetime.now(UTC)))
    signal = Signal(
        strategy_id=strategy.id,
        instrument_id=inst.id,
        signal_type=SignalType.BUY,
        mode="paper",
        price=price,
        confidence=0.7,
        stop_loss=price * 0.96,
        take_profit=price * 1.08,
        horizon_days=5,
        features={"model": "swing_classifier:v9", "probability": 0.9},
        generated_at=datetime.now(UTC),
    )
    db.add(signal)
    db.commit()
    position = execution.open_position(db, strategy, inst, signal, 20)
    assert position is not None
    return {"inst": inst, "strategy": strategy, "signal": signal, "position": position}


def _set_price(db, inst, price):
    quote = db.execute(select(Quote).where(Quote.instrument_id == inst.id)).scalar_one()
    quote.last_price = price
    db.commit()


def _diff(a: dict, b: dict) -> list:
    """Readable difference of two snapshots: [(path, left, right)]."""
    out = []
    for key in sorted(set(a) | set(b)):
        x, y = a.get(key), b.get(key)
        if isinstance(x, dict) and isinstance(y, dict):
            out += [(f"{key}.{p}", left, right) for p, left, right in _diff(x, y)]
        elif isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
            for i, (xi, yi) in enumerate(zip(x, y, strict=True)):
                out += [(f"{key}[{i}].{p}", left, right) for p, left, right in _diff(xi, yi)]
        elif x != y:
            out.append((key, x, y))
    return out


def _snapshot(db, case: dict) -> dict:
    inst, signal, position = case["inst"], case["signal"], case["position"]
    db.refresh(signal)
    db.refresh(position)
    orders = db.execute(select(Order).where(Order.instrument_id == inst.id).order_by(Order.id)).scalars()
    trades = db.execute(select(Trade).where(Trade.position_id == position.id).order_by(Trade.id)).scalars()
    return {
        "signal": _row(signal),
        "position": _row(position),
        "orders": [_row(o) for o in orders],
        "trades": [_row(t) for t in trades],
    }


def _variants(db, monkeypatch) -> dict[str, dict]:
    """The same entry five ways: record written / old code (no record code at all) / the write raises /
    the database refuses the row / the table does not exist."""
    cases = {"present": _book(db, "A")}
    with monkeypatch.context() as m:
        m.setattr(position_policy, "record", lambda *a, **kw: None)
        cases["old_code"] = _book(db, "B")
    with monkeypatch.context() as m:

        def boom(**kwargs):
            raise RuntimeError("write failed")

        m.setattr(position_policy, "PositionPolicy", boom)
        cases["raises"] = _book(db, "C")
    with monkeypatch.context() as m:
        real = PositionPolicy

        def too_long(**kwargs):  # a value the column cannot hold: the database says no at flush
            return real(**{**kwargs, "strategy_type": "x" * 200})

        m.setattr(position_policy, "PositionPolicy", too_long)
        cases["db_refuses"] = _book(db, "D")
    # Only the normal booking left a record; the three failing ones left nothing, not even a fragment.
    kept = db.execute(select(PositionPolicy.position_id)).scalars().all()
    assert kept == [cases["present"]["position"].id]
    db.execute(text("DROP TABLE position_policies"))  # transactional: undone when the test ends
    cases["table_missing"] = _book(db, "E")
    return cases


def test_booking_signal_orders_and_position_are_identical_with_or_without_the_record(db_session, monkeypatch):
    cases = _variants(db_session, monkeypatch)
    snaps = {name: _snapshot(db_session, case) for name, case in cases.items()}
    assert snaps["present"]["position"]["quantity"] == 20
    assert len(snaps["present"]["orders"]) == 1
    for name, snap in snaps.items():
        assert not _diff(snap, snaps["present"]), (name, _diff(snap, snaps["present"]))


def test_exits_and_trades_are_identical_with_or_without_the_record(db_session, monkeypatch):
    cases = _variants(db_session, monkeypatch)
    entry = cases["present"]["position"].entry_price
    # One tick at the part-sale level, then the stop: every variant must sell, book and close the same way.
    for case in cases.values():
        _set_price(db_session, case["inst"], entry * (1 + settings.ML_FIRST_TARGET_PCT))
    first = execution.check_exits(db_session)
    assert {t.exit_reason for t in first} == {ExitReason.SCALE_OUT}
    assert len(first) == len(cases)
    for case in cases.values():
        _set_price(db_session, case["inst"], entry * 0.90)
    second = execution.check_exits(db_session)
    assert len(second) == len(cases)
    snaps = {name: _snapshot(db_session, case) for name, case in cases.items()}
    assert [t["exit_reason"] for t in snaps["present"]["trades"]] == [
        ExitReason.SCALE_OUT,
        ExitReason.STOP_LOSS_HIT,
    ]
    assert cases["present"]["position"].status == PositionStatus.CLOSED
    for name, snap in snaps.items():
        assert not _diff(snap, snaps["present"]), (name, _diff(snap, snaps["present"]))


def test_a_refused_write_leaves_the_entry_whole_and_the_outer_transaction_usable(db_session, monkeypatch):
    real = PositionPolicy
    monkeypatch.setattr(
        position_policy, "PositionPolicy", lambda **kw: real(**{**kw, "strategy_type": "x" * 200})
    )
    case = _book(db_session, "F")
    position = db_session.get(Position, case["position"].id)
    order = db_session.execute(select(Order).where(Order.instrument_id == case["inst"].id)).scalar_one()
    assert position.quantity == 20 and position.status == PositionStatus.OPEN
    assert order.position_id == position.id and case["signal"].was_executed is True
    assert db_session.execute(select(PositionPolicy)).first() is None  # nothing half-written
    # The session and its outer transaction still work: more writes, a commit, a read.
    db_session.add(Instrument(instrument_token=next(_TOKEN), tradingsymbol="VERAFTER", exchange="NSE"))
    db_session.commit()
    assert db_session.execute(select(Instrument).where(Instrument.tradingsymbol == "VERAFTER")).scalar_one()
    assert db_session.connection().execute(text("SELECT 1")).scalar_one() == 1
    assert db_session.get_transaction() is not None


def test_a_missing_table_leaves_the_entry_whole_and_the_outer_transaction_usable(db_session):
    db_session.execute(text("DROP TABLE position_policies"))
    case = _book(db_session, "G")
    assert "position_policies" not in inspect(db_session.connection()).get_table_names()
    assert db_session.get(Position, case["position"].id).quantity == 20
    assert db_session.execute(select(Order).where(Order.position_id == case["position"].id)).scalar_one()
    # A second entry after the failure works the same, and so does a close.
    again = _book(db_session, "H")
    assert again["position"].id != case["position"].id
    trade = execution.close_position(db_session, again["position"], None, ExitReason.MANUAL)
    assert trade is not None and again["position"].status == PositionStatus.CLOSED


def test_the_positions_own_errors_still_surface_unchanged(db_session):
    """The record's flush runs first and outside the guard, so a bad position fails exactly as before."""
    inst = Instrument(instrument_token=next(_TOKEN), tradingsymbol="VERBAD", exchange="NSE")
    strategy = Strategy(name="ver_bad", strategy_type="ml_swing", mode="paper")
    db_session.add_all([inst, strategy])
    db_session.flush()
    with pytest.raises(IntegrityError):
        execution._finalize_open_position(
            db_session, strategy, inst, "paper", None, 100.0, 1.0, 1.0, 96.0, 108.0, datetime.now(UTC)
        )


def test_an_existing_position_gets_no_backfilled_record_and_an_add_never_rewrites_one(db_session):
    old = _book(db_session, "OLD")
    db_session.delete(db_session.get(PositionPolicy, old["position"].id))  # as if opened before L5
    db_session.commit()
    kept = _book(db_session, "NEW")
    before = _all_columns(db_session.get(PositionPolicy, kept["position"].id))

    for case in (old, kept):  # buy more of each, through the real entry path
        again = Signal(
            strategy_id=case["strategy"].id,
            instrument_id=case["inst"].id,
            signal_type=SignalType.BUY,
            mode="paper",
            price=1010.0,
            confidence=0.9,
            stop_loss=900.0,
            take_profit=1200.0,
            horizon_days=15,
            features={"model": "other:v1"},
            generated_at=datetime.now(UTC),
        )
        db_session.add(again)
        db_session.commit()
        grown = execution.open_position(db_session, case["strategy"], case["inst"], again, 5)
        assert grown.id == case["position"].id and grown.quantity == 25

    assert db_session.get(PositionPolicy, old["position"].id) is None  # never invented
    assert _all_columns(db_session.get(PositionPolicy, kept["position"].id)) == before  # never rewritten


def _all_columns(obj) -> dict:
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}


def test_exits_and_closing_never_touch_the_record(db_session):
    case = _book(db_session, "EXIT")
    before = _all_columns(db_session.get(PositionPolicy, case["position"].id))
    entry = case["position"].entry_price
    _set_price(db_session, case["inst"], entry * (1 + settings.ML_FIRST_TARGET_PCT))
    execution.check_exits(db_session)
    _set_price(db_session, case["inst"], entry * 0.90)
    execution.check_exits(db_session)
    assert case["position"].status == PositionStatus.CLOSED
    assert _all_columns(db_session.get(PositionPolicy, case["position"].id)) == before


def test_deleting_a_position_deletes_its_record_and_nothing_else(db_session):
    one = execution.manual_open_position(
        db_session, _strategy(db_session, "ver_del_a"), _instrument(db_session, "VERDELA"), 3, 100.0
    )
    two = execution.manual_open_position(
        db_session, _strategy(db_session, "ver_del_b"), _instrument(db_session, "VERDELB"), 4, 100.0
    )
    one_id, two_id = one.id, two.id
    assert db_session.get(PositionPolicy, one_id) and db_session.get(PositionPolicy, two_id)
    db_session.execute(text("DELETE FROM positions WHERE id = :id"), {"id": one_id})  # the database cascades
    db_session.expire_all()
    assert db_session.get(PositionPolicy, one_id) is None
    assert db_session.get(PositionPolicy, two_id) is not None
    fk = inspect(db_session.connection()).get_foreign_keys("position_policies")
    assert [(f["referred_table"], f["options"].get("ondelete")) for f in fk] == [("positions", "CASCADE")]


def _instrument(db, symbol):
    inst = Instrument(instrument_token=next(_TOKEN), tradingsymbol=symbol, exchange="NSE")
    db.add(inst)
    db.flush()
    return inst


def _strategy(db, name):
    s = Strategy(name=name, strategy_type="ml_swing", mode="paper", execution_mode="advisory")
    db.add(s)
    db.flush()
    return s
