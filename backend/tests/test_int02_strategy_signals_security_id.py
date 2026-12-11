"""INT-02: `GET /strategies/{id}/signals` and `GET /signals` carry the permanent stock id (SignalOut).

Renamed stock: the instrument row has the new symbol, the stock keeps one id. Fictional data only."""

from __future__ import annotations

from datetime import UTC, date, datetime

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.db.models.trading import Signal, Strategy

HEADERS = {"X-API-Key": "test-api-key"}


def _seed(db):
    r = seed_renamed_stock(db, renamed_on=date(2026, 11, 10))
    r.instrument.security_id = r.security_id
    strat = Strategy(
        name="int02b_ml",
        strategy_type="ml_swing",
        mode="paper",
        is_active=True,
        params={},
        execution_mode="advisory",
    )
    db.add(strat)
    db.flush()
    db.add(
        Signal(
            strategy_id=strat.id,
            instrument_id=r.instrument.id,
            signal_type="BUY",
            mode="paper",
            price=100.0,
            confidence=0.9,
            features={},
            generated_at=datetime.now(UTC),
        )
    )
    db.commit()
    return r, strat


def test_strategy_signals_carry_the_stock_id_of_a_renamed_stock(client, db_session):
    r, strat = _seed(db_session)
    rows = client.get(f"/api/v1/strategies/{strat.id}/signals", headers=HEADERS).json()
    assert [x["tradingsymbol"] for x in rows] == [r.new_symbol]
    assert rows[0]["security_id"] == r.security_id


def test_the_signal_history_carries_it_too(client, db_session):
    r, _ = _seed(db_session)
    rows = client.get("/api/v1/signals", headers=HEADERS).json()
    row = next(x for x in rows if x["tradingsymbol"] == r.new_symbol)
    assert row["security_id"] == r.security_id
