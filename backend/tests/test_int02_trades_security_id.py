"""INT-02: closed trades carry the permanent stock id; `symbol` stays as traded.

Renamed stock: the instrument row has the new symbol, the trade row keeps the symbol it was traded under, and
both trades of the stock share one id. Fictional data only.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from identity_fixtures import seed_renamed_stock
from swing_trade_ml.db.models.trading import Strategy, Trade

HEADERS = {"X-API-Key": "test-api-key"}


def _trade(db, strat, inst, symbol, days_ago):
    now = datetime.now(UTC)
    db.add(
        Trade(
            strategy_id=strat.id,
            instrument_id=inst.id,
            mode="paper",
            symbol=symbol,
            quantity=1,
            entry_price=100.0,
            exit_price=104.0,
            entry_at=now - timedelta(days=days_ago + 3),
            exit_at=now - timedelta(days=days_ago),
            holding_days=3,
            gross_pnl=4.0,
            charges=0.5,
            net_pnl=3.5,
            return_pct=0.035,
            exit_reason="TARGET_HIT",
            is_win=True,
        )
    )


def test_trades_carry_the_stock_id_across_a_rename(client, db_session):
    r = seed_renamed_stock(db_session, renamed_on=date(2026, 11, 10))
    r.instrument.security_id = r.security_id
    strat = Strategy(
        name="int02c_ml",
        strategy_type="ml_swing",
        mode="paper",
        is_active=True,
        params={},
        execution_mode="advisory",
    )
    db_session.add(strat)
    db_session.flush()
    _trade(db_session, strat, r.instrument, r.old_symbol, 40)  # traded under the old symbol
    _trade(db_session, strat, r.instrument, r.new_symbol, 5)
    db_session.commit()

    rows = client.get("/api/v1/portfolio/trades?all_time=true", headers=HEADERS).json()
    mine = [x for x in rows if x["symbol"] in (r.old_symbol, r.new_symbol)]
    assert {x["symbol"] for x in mine} == {
        r.old_symbol,
        r.new_symbol,
    }  # each keeps the symbol it was traded under
    assert {x["security_id"] for x in mine} == {r.security_id}  # one stock, one id
