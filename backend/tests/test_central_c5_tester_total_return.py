"""C5 (CENTRALIZATION audit): the paper total return % is the server's, over EVERY trade, not the screen's
over the latest 500. Fictional data only."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.trading import Trade
from swing_trade_ml.services import tester_paper


@pytest.fixture(autouse=True)
def _tester(monkeypatch):
    from swing_trade_ml.brokers import paper

    monkeypatch.setattr(paper, "_utcnow", lambda: datetime(2026, 10, 3, 6, 30, tzinfo=UTC))
    monkeypatch.setattr(settings, "PAPER_TESTER_ENABLED", True)
    monkeypatch.setattr(settings, "PAPER_TESTER_STARTING_CAPITAL", 100_000_000.0)
    monkeypatch.setattr(settings, "TRADING_MODE", "paper")


def _stock(db, symbol="C5STK", token=885001):
    inst = Instrument(
        instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_watchlisted=True, is_active=True
    )
    db.add(inst)
    db.flush()
    db.add(
        Candle(
            instrument_id=inst.id,
            interval="day",
            ts=datetime(2026, 10, 1, 18, 30, tzinfo=UTC),
            open=100,
            high=101,
            low=99,
            close=100.0,
            volume=100_000,
        )
    )
    db.flush()
    return inst


def _closed_trades(db, inst, strategy_id, n, *, net=1.0, qty=10, entry=100.0):
    at = datetime(2026, 9, 1, tzinfo=UTC)
    for _ in range(n):
        db.add(
            Trade(
                strategy_id=strategy_id,
                instrument_id=inst.id,
                mode="paper",
                symbol=inst.tradingsymbol,
                quantity=qty,
                entry_price=entry,
                exit_price=entry + net / qty,
                entry_at=at,
                exit_at=at,
                holding_days=1,
                gross_pnl=net,
                charges=0.0,
                net_pnl=net,
                return_pct=net / (qty * entry),
                is_win=net > 0,
            )
        )
    db.flush()


def test_the_total_return_covers_every_closed_trade_not_just_the_latest_500(db_session):
    inst = _stock(db_session)
    pos = tester_paper.paper_buy(db_session, "C5STK", 10, "large")
    _closed_trades(
        db_session, inst, pos.strategy_id, 700
    )  # 700 closed trades of cost 1,000 and profit 1 each
    stats = tester_paper.performance_stats(db_session)
    open_cost = pos.entry_price * pos.quantity
    cost = 700 * 1000.0 + open_cost
    assert stats["total_cost"] == pytest.approx(cost)
    assert stats["total_pnl_pct"] == pytest.approx(stats["total_pnl"] / cost)
    # what the screen used to compute (latest 500 only) would have been larger
    short = stats["total_pnl"] / (500 * 1000.0 + open_cost)
    assert stats["total_pnl_pct"] < short


def test_no_trades_and_no_positions_gives_no_percentage(db_session):
    stats = tester_paper.performance_stats(db_session)
    assert stats["total_cost"] == 0 and stats["total_pnl_pct"] is None
