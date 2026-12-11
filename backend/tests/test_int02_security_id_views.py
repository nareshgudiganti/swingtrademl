"""INT-02 (backend): responses a screen joined on a symbol alone now also carry the permanent stock id.

Each test uses a RENAMED stock: the instrument row has the new symbol, the stock keeps its one permanent id.
Additive fields only. Fictional stocks only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.db.models.trading import Signal, Strategy

HEADERS = {"X-API-Key": "test-api-key"}


@pytest.fixture()
def renamed(db_session):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    r.instrument.security_id = r.security_id
    db_session.flush()
    strat = Strategy(
        name="int02_ml",
        strategy_type="ml_swing",
        mode="paper",
        is_active=True,
        params={},
        execution_mode="advisory",
    )
    db_session.add(strat)
    db_session.flush()
    db_session.add(
        Signal(
            strategy_id=strat.id,
            instrument_id=r.instrument.id,
            signal_type="BUY",
            mode="paper",
            price=100.0,
            confidence=0.9,
            stop_loss=96.0,
            take_profit=108.0,
            reason="int02 test",
            features={},
            generated_at=datetime.now(UTC),
        )
    )
    db_session.commit()
    return r


def _find(rows, symbol):
    return next(x for x in rows if x["symbol"] == symbol)


@pytest.mark.parametrize(
    "path", ["/signals/latest", "/signals/picks", "/signals/buy-list", "/signals/top-picks"]
)
def test_signal_feeds_carry_the_stock_id_of_a_renamed_stock(client, renamed, path):
    resp = client.get(f"/api/v1/{path.lstrip('/')}", headers=HEADERS)
    assert resp.status_code == 200
    row = _find(resp.json(), renamed.new_symbol)
    assert row["security_id"] == renamed.security_id


def test_score_trail_lines_carry_the_stock_id(client, renamed, monkeypatch):
    from swing_trade_ml.core.config import settings

    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)
    b = client.get(f"/api/v1/brain/score-trail/{renamed.new_symbol}", headers=HEADERS)
    assert b.status_code == 200 and b.json()["security_id"] == renamed.security_id
    m = client.get(f"/api/v1/ml/score-trail/{renamed.new_symbol}", headers=HEADERS)
    assert m.status_code == 200 and m.json()["security_id"] == renamed.security_id


def test_real_holdings_carry_the_stock_id(client, renamed, monkeypatch):
    import swing_trade_ml.api.v1.endpoints.portfolio as portfolio

    monkeypatch.setattr(
        portfolio,
        "_load_kite_holdings",
        lambda db: [
            {
                "tradingsymbol": renamed.new_symbol,
                "exchange": "NSE",
                "quantity": 3,
                "average_price": 100.0,
                "last_price": 101.0,
            },
            {
                "tradingsymbol": "NOSUCHFX1",
                "exchange": "NSE",
                "quantity": 1,
                "average_price": 1.0,
                "last_price": 1.0,
            },
        ],
    )
    rows = client.get("/api/v1/portfolio/holdings", headers=HEADERS).json()
    assert _find(rows, renamed.new_symbol)["security_id"] == renamed.security_id
    assert _find(rows, "NOSUCHFX1")["security_id"] is None  # unknown: never guessed
