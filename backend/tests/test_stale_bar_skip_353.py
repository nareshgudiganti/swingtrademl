"""#353: the v1 scan and the watchlist prediction skip a stock whose newest daily bar is stale or missing.

Owner decision 2 Dec 2026: use `core/bar_freshness.py`, record the reason, no age number. Skipping may only
hold back NEW entries and new scores; a held position keeps its exits (the 60-second `check_exits` sweep
reads live prices, never daily candles).
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd

from swing_trade_ml.core.enums import SignalType
from swing_trade_ml.db.models.market import Candle, Instrument, Quote
from swing_trade_ml.db.models.trading import Position, Strategy
from swing_trade_ml.ml import predict
from swing_trade_ml.services import bar_gate, engine, watchlist_prediction
from swing_trade_ml.strategies.base import SignalDecision

# Wed 2 Dec 2026, 16:00 IST: the 2 Dec session has closed, so the expected bar is 2 Dec.
NOW = datetime(2026, 12, 2, 10, 30, tzinfo=UTC)
FRESH = datetime(2026, 12, 1, 18, 30, tzinfo=UTC)  # 2 Dec IST midnight
AWAITING = datetime(2026, 11, 30, 18, 30, tzinfo=UTC)  # 1 Dec IST midnight: due only by the next open
# Wed 2 Dec 2026, 08:00 IST: before the open, so the expected session is 1 Dec and a 30 Nov bar is awaiting.
PRE_OPEN = datetime(2026, 12, 2, 2, 30, tzinfo=UTC)
PRE_AWAITING = datetime(2026, 11, 29, 18, 30, tzinfo=UTC)  # 30 Nov IST midnight
STALE = datetime(2026, 11, 26, 18, 30, tzinfo=UTC)  # 27 Nov IST midnight: overdue


def _frame(ts: datetime | None) -> pd.DataFrame:
    if ts is None:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])
    return pd.DataFrame(
        {
            "ts": [pd.Timestamp(ts)],
            "open": [100.0],
            "high": [101.0],
            "low": [99.0],
            "close": [100.0],
            "volume": [1e6],
        }
    )


# ----------------------------------------------------------------- the helper --


def test_ist_day_uses_the_ist_calendar_day_not_utc():
    assert str(bar_gate.ist_day(FRESH)) == "2026-12-02"


def test_skip_reason_names_stale_and_missing_only():
    assert bar_gate.skip_reason(bar_gate.ist_day(FRESH), NOW) is None
    # Intraday / before the open an awaiting bar is not skipped; after the close it is late (below).
    assert bar_gate.skip_reason(bar_gate.ist_day(PRE_AWAITING), PRE_OPEN) is None
    stale = bar_gate.skip_reason(bar_gate.ist_day(STALE), NOW)
    assert stale and "stale" in stale and "27 Nov" in stale
    missing = bar_gate.skip_reason(None, NOW)
    assert missing and "missing" in missing


# ------------------------------------------------------------------- the scan --


def _scan(
    monkeypatch,
    frames: dict[int, pd.DataFrame],
    decisions: dict[int, SignalDecision],
    held=frozenset(),
    now: datetime = NOW,
):
    """One scan over instruments 1..n; returns (result, [(instrument id, signal) sent to execution])."""
    strategy = Strategy(
        id=1, name="scan", mode="paper", strategy_type="ml_swing", execution_mode="auto", max_positions=10
    )
    items = [SimpleNamespace(id=i, tradingsymbol=f"S{i}") for i in frames]
    evaluated: list[int] = []

    def evaluate(df, inst, db):
        evaluated.append(inst.id)
        return decisions[inst.id]

    impl = SimpleNamespace(min_bars_required=lambda: 1, evaluate=evaluate)
    monkeypatch.setattr(engine, "get_strategy", lambda *a: impl)
    monkeypatch.setattr(engine, "eligible_instruments", lambda *a: items)
    monkeypatch.setattr(engine, "load_candles", lambda db, iid, *a, **kw: frames[iid])
    monkeypatch.setattr(engine, "_held_instrument_ids", lambda db, s: set(held))
    monkeypatch.setattr(engine.risk, "open_position_count", lambda db, mode, strategy_id=None: 0)
    monkeypatch.setattr(engine.risk, "active_strategy_count", lambda db, mode: 1)
    monkeypatch.setattr(engine, "portfolio_value_and_cash", lambda db, mode: (1_000_000.0, 1_000_000.0))
    scores: list = []
    monkeypatch.setattr(
        engine.score_history, "record_stock_scores", lambda db, rows, exit_at: scores.extend(rows)
    )
    sent: list[tuple[int, SignalType]] = []

    def process(db, strategy, instrument, decision, ranked_out_reason=None):
        sent.append((instrument.id, decision.signal))
        return SimpleNamespace(was_executed=False)

    monkeypatch.setattr(engine, "process_decision", process)
    result = engine.run_strategy(Mock(), strategy, now=now)
    return result, sent, evaluated, scores


def _buy(conf=0.9):
    return SignalDecision(SignalType.BUY, 100.0, conf, features={"probability": conf, "model": "m:1"})


def test_a_fresh_bar_is_scored_as_before(monkeypatch):
    result, sent, evaluated, scores = _scan(monkeypatch, {1: _frame(FRESH)}, {1: _buy()})
    assert evaluated == [1]
    assert sent == [(1, SignalType.BUY)]
    assert result.skipped == []
    assert len(scores) == 1


def test_an_awaiting_bar_is_not_skipped_when_the_run_is_not_after_close(monkeypatch):
    result, sent, _, _ = _scan(monkeypatch, {1: _frame(PRE_AWAITING)}, {1: _buy()}, now=PRE_OPEN)
    assert sent == [(1, SignalType.BUY)]
    assert result.skipped == []


def test_intraday_run_with_yesterdays_bar_is_scored_as_before(monkeypatch):
    mid_session = datetime(2026, 12, 2, 6, 30, tzinfo=UTC)  # 12:00 IST, market open
    result, sent, _, _ = _scan(monkeypatch, {1: _frame(AWAITING)}, {1: _buy()}, now=mid_session)
    assert sent == [(1, SignalType.BUY)]
    assert result.skipped == []


def test_after_close_a_late_bar_is_skipped_others_scored(monkeypatch):
    result, sent, evaluated, scores = _scan(
        monkeypatch, {1: _frame(AWAITING), 2: _frame(FRESH)}, {1: _buy(), 2: _buy(0.8)}
    )
    assert evaluated == [2] and sent == [(2, SignalType.BUY)]
    assert [row[0] for row in scores] == [2]
    assert len(result.skipped) == 1
    assert "S1" in result.skipped[0] and "late" in result.skipped[0]


def test_after_close_with_todays_bar_present_is_scored(monkeypatch):
    result, sent, _, _ = _scan(monkeypatch, {1: _frame(FRESH)}, {1: _buy()})
    assert sent == [(1, SignalType.BUY)] and result.skipped == []


def test_a_held_stock_with_a_late_bar_gets_no_buy_or_hold_but_may_exit(monkeypatch):
    hold = SignalDecision(SignalType.HOLD, 100.0, 0.5, features={"probability": 0.5})
    for decision in (_buy(), hold):
        _, sent, _, scores = _scan(monkeypatch, {1: _frame(AWAITING)}, {1: decision}, held={1})
        assert sent == [] and scores == []
    exit_ = SignalDecision(SignalType.EXIT, 100.0, 0.9, features={"probability": 0.1})
    result, sent, _, scores = _scan(monkeypatch, {1: _frame(AWAITING)}, {1: exit_}, held={1})
    assert sent == [(1, SignalType.EXIT)] and scores == []
    assert "late" in result.skipped[0] and "Held" in result.skipped[0]


def test_a_stale_bar_is_not_scored_and_the_reason_is_recorded(monkeypatch):
    result, sent, evaluated, scores = _scan(
        monkeypatch, {1: _frame(STALE), 2: _frame(FRESH)}, {1: _buy(), 2: _buy(0.8)}
    )
    assert evaluated == [2]  # the stale stock never reaches the model
    assert sent == [(2, SignalType.BUY)]
    assert [row[0] for row in scores] == [2]  # and earns no score-history row
    assert len(result.skipped) == 1
    assert "S1" in result.skipped[0] and "stale" in result.skipped[0] and "27 Nov" in result.skipped[0]


def test_a_stock_with_no_bars_is_skipped_as_missing(monkeypatch):
    result, sent, evaluated, _ = _scan(monkeypatch, {1: _frame(None)}, {1: _buy()})
    assert evaluated == [] and sent == []
    assert "missing" in result.skipped[0]


def test_a_held_stock_on_a_stale_bar_gets_no_buy_and_no_hold(monkeypatch):
    hold = SignalDecision(SignalType.HOLD, 100.0, 0.5, features={"probability": 0.5})
    for decision in (_buy(), hold):
        result, sent, _, scores = _scan(monkeypatch, {1: _frame(STALE)}, {1: decision}, held={1})
        assert sent == []
        assert scores == []
        assert "Held" in result.skipped[0]


def test_a_held_stock_on_a_stale_bar_can_still_get_a_model_exit(monkeypatch):
    exit_ = SignalDecision(SignalType.EXIT, 100.0, 0.9, features={"probability": 0.1})
    result, sent, _, scores = _scan(monkeypatch, {1: _frame(STALE)}, {1: exit_}, held={1})
    assert sent == [(1, SignalType.EXIT)]  # an exit moves toward caution, so it is never held back
    assert scores == []  # but a stale bar still earns no score-history row
    assert "stop-loss and target still run" in result.skipped[0]


def test_a_stale_stock_that_is_not_held_never_exits_or_buys(monkeypatch):
    exit_ = SignalDecision(SignalType.EXIT, 100.0, 0.9, features={"probability": 0.1})
    _, sent, evaluated, _ = _scan(monkeypatch, {1: _frame(STALE)}, {1: exit_}, held=set())
    assert evaluated == [] and sent == []


def test_held_instrument_ids_reads_open_positions_of_this_strategy(db_session):
    strat = Strategy(name="held_ids_353", strategy_type="ml_swing", mode="paper")
    other = Strategy(name="held_ids_353_other", strategy_type="ml_swing", mode="paper")
    held = Instrument(
        instrument_token=353001, tradingsymbol="ZZZHELD353", exchange="NSE", is_watchlisted=True
    )
    closed = Instrument(
        instrument_token=353002, tradingsymbol="ZZZCLOSED353", exchange="NSE", is_watchlisted=True
    )
    db_session.add_all([strat, other, held, closed])
    db_session.flush()
    for inst, owner, status in ((held, strat, "OPEN"), (closed, strat, "CLOSED"), (held, other, "OPEN")):
        db_session.add(
            Position(
                strategy_id=owner.id,
                instrument_id=inst.id,
                mode="paper",
                status=status,
                quantity=1,
                entry_price=100.0,
                entry_at=datetime.now(UTC),
                current_price=100.0,
            )
        )
    db_session.commit()
    assert engine._held_instrument_ids(db_session, strat) == {held.id}


# ------------------------------------------------------ the watchlist prediction --


def _watchlisted(db_session, symbol: str, token: int, bar_ts: datetime | None) -> Instrument:
    inst = Instrument(
        instrument_token=token, tradingsymbol=symbol, exchange="NSE", is_watchlisted=True, is_active=True
    )
    db_session.add(inst)
    db_session.flush()
    if bar_ts is not None:
        db_session.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=bar_ts,
                open=100,
                high=101,
                low=99,
                close=100,
                volume=1000,
            )
        )
    db_session.flush()
    return inst


def test_watchlist_prediction_skips_stale_and_missing_and_records_why(db_session, monkeypatch):
    fresh = _watchlisted(db_session, "ZZZ353FRESH", 353101, FRESH)
    stale = _watchlisted(db_session, "ZZZ353STALE", 353102, STALE)
    none = _watchlisted(db_session, "ZZZ353NONE", 353103, None)
    mine = {fresh.id, stale.id, none.id}
    db_session.commit()

    monkeypatch.setattr(
        watchlist_prediction,
        "get_active_model",
        lambda db, name: SimpleNamespace(id=1, name="m", label_kind="x"),
    )
    seen: list[int] = []

    def fake_predict(db, inst, model, interval="day"):
        seen.append(inst.id)
        return None

    monkeypatch.setattr(predict, "predict_instrument", fake_predict)
    reasons: list[str] = []
    watchlist_prediction.predict_watchlist_fresh(db_session, persist=False, skipped=reasons, now=NOW)

    assert fresh.id in seen
    assert stale.id not in seen and none.id not in seen
    assert mine.isdisjoint(set(seen) - {fresh.id})
    assert any("ZZZ353STALE" in r and "stale" in r for r in reasons)
    assert any("ZZZ353NONE" in r and "missing" in r for r in reasons)
    assert not any("ZZZ353FRESH" in r for r in reasons)


def test_watchlist_prediction_after_close_skips_a_late_stock(db_session, monkeypatch):
    fresh = _watchlisted(db_session, "ZZZ353F2", 353121, FRESH)
    late = _watchlisted(db_session, "ZZZ353LATE", 353122, AWAITING)
    db_session.commit()
    monkeypatch.setattr(
        watchlist_prediction,
        "get_active_model",
        lambda db, name: SimpleNamespace(id=1, name="m", label_kind="x"),
    )
    seen: list[int] = []
    monkeypatch.setattr(
        predict, "predict_instrument", lambda db, inst, model, interval="day": seen.append(inst.id)
    )
    reasons: list[str] = []
    watchlist_prediction.predict_watchlist_fresh(db_session, persist=False, skipped=reasons, now=NOW)
    assert fresh.id in seen and late.id not in seen
    assert any("ZZZ353LATE" in r and "late" in r for r in reasons)
    reasons.clear()
    seen.clear()
    watchlist_prediction.predict_watchlist_fresh(
        db_session, persist=False, skipped=reasons, now=datetime(2026, 12, 2, 6, 30, tzinfo=UTC)
    )
    assert late.id in seen and not any("LATE" in r for r in reasons)  # intraday: unchanged


def test_a_failing_freshness_check_skips_that_stock_and_the_batch_continues(db_session, monkeypatch):
    bad = _watchlisted(db_session, "ZZZ353BAD", 353111, AWAITING)  # the one bar day the fake gate fails on
    good = _watchlisted(db_session, "ZZZ353GOOD", 353112, FRESH)
    db_session.commit()
    monkeypatch.setattr(
        watchlist_prediction,
        "get_active_model",
        lambda db, name: SimpleNamespace(id=1, name="m", label_kind="x"),
    )
    seen: list[int] = []
    monkeypatch.setattr(
        predict, "predict_instrument", lambda db, inst, model, interval="day": seen.append(inst.id)
    )
    real = bar_gate.skip_reason

    def gated(day, now):
        if day == bar_gate.ist_day(AWAITING):
            raise RuntimeError("boom")
        return real(day, now)

    monkeypatch.setattr(bar_gate, "skip_reason", gated)
    reasons: list[str] = []
    watchlist_prediction.predict_watchlist_fresh(db_session, persist=False, skipped=reasons, now=NOW)

    assert bad.id not in seen and good.id in seen
    assert any("ZZZ353BAD" in r and "freshness check failed" in r for r in reasons)


# ------------------------------------------------- held positions keep their stops --


def test_a_held_position_still_hits_its_stop_and_target_when_todays_bar_is_missing(db_session, monkeypatch):
    """The stop-loss sweep reads live prices, not daily candles: with no candle at all for the stock
    (the extreme of a missing bar) the stop and the target still close the position."""
    from swing_trade_ml.brokers.paper import PaperBroker
    from swing_trade_ml.services import execution

    monkeypatch.setattr(execution.notifier, "send_sync", lambda *a, **kw: None)
    for symbol, token, price, stop, target, reason in (
        ("ZZZ353STOP", 353201, 90.0, 95.0, 120.0, "STOP_LOSS_HIT"),
        ("ZZZ353TGT", 353202, 130.0, 80.0, 120.0, "TARGET_HIT"),
    ):
        monkeypatch.setattr(PaperBroker, "get_ltp", lambda self, keys, db, p=price: dict.fromkeys(keys, p))
        strat = Strategy(name=f"stale353_{symbol}", strategy_type="ml_swing", mode="paper")
        db_session.add(strat)
        inst = _watchlisted(db_session, symbol, token, None)  # no daily candles whatsoever
        db_session.add(Quote(instrument_id=inst.id, last_price=price, ts=datetime.now(UTC)))
        db_session.flush()
        pos = Position(
            strategy_id=strat.id,
            instrument_id=inst.id,
            mode="paper",
            status="OPEN",
            quantity=10,
            entry_price=100.0,
            entry_at=datetime.now(UTC),
            current_price=100.0,
            stop_loss=stop,
            take_profit=target,
        )
        db_session.add(pos)
        db_session.commit()

        closed = execution.check_exits(db_session)

        assert reason in [t.exit_reason for t in closed], symbol
        assert db_session.get(Position, pos.id).status == "CLOSED"
