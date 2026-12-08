# ruff: noqa: E501 (long plain-English test text)
"""M3 verification set (8 Dec 2026): tests that close test-only gaps. Nothing here changes the app.

#253  The real ml_swing strategy, run through the v1 scan, never turns a stale newest bar into a BUY.
      tests/test_no_trade_missing_risk.py pins the engine gate with a stub strategy, and keeps a strict xfail
      showing that the strategy on its own still scores a stale bar. Here the REAL strategy sits behind the
      engine: a stale bar on a stock that is not held never reaches evaluate(); on a held stock, evaluate()
      may run but a BUY is dropped (only a model exit may pass).
#261  The checks each decision saved reach a customer only as name, state and required, never the reason
      text or values, and never the account safety check (owner decision 5 Dec, #386). The unit tests in
      test_brain_decision_checks_out_386.py call _decision_out directly; these go through the API as a member.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.market_session import IST, last_closed_trading_day
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.market import Candle
from swing_trade_ml.db.models.session import User
from swing_trade_ml.services import engine
from swing_trade_ml.services.plans import set_plans_enabled
from test_portfolio_risk_layer import _instrument, _strategy

# ------------------------------------------------------------------ #253: real ml_swing behind the scan gate

# Same fixed clock as test_no_trade_missing_risk.py: Wed 2 Dec 2026, 16:00 IST, after the session's bar is final.
SCAN_NOW = datetime(2026, 12, 2, 10, 30, tzinfo=UTC)
BARS = 320  # above ml_swing's 260-bar minimum


def _stub_ml_swing_inputs(monkeypatch):
    """The trained model and the market-context loaders replaced by fixed stand-ins that always say BUY."""
    import numpy as np
    import pandas as pd

    from swing_trade_ml.strategies import ml_swing

    class Estimator:
        def predict_proba(self, x):
            return np.array([[0.05, 0.95]])

    class Scaler:
        def transform(self, x):
            return x

    bundle = {"feature_names": ["f"], "scaler": Scaler(), "estimator": Estimator()}
    model = SimpleNamespace(
        name="swing_classifier",
        version="v-test",
        prediction_horizon_days=15,
        label_kind="barrier",
        target_return_pct=0.08,
        stop_return_pct=0.04,
    )
    empty = pd.DataFrame(columns=["ts", "close"])
    monkeypatch.setattr(ml_swing, "get_active_model", lambda db_, name: model)
    monkeypatch.setattr(ml_swing, "_get_bundle", lambda m: bundle)
    for loader in ("load_index_candles", "load_sector_candles", "load_vix_candles", "load_market_breadth"):
        monkeypatch.setattr(ml_swing, loader, lambda *a, **k: empty)
    monkeypatch.setattr(
        ml_swing,
        "build_features",
        lambda d, *a, **k: pd.DataFrame({"f": [1.0] * len(d), "nifty_trend_regime": [1.0] * len(d)}),
    )
    return ml_swing


def _scan_real_ml_swing(db, monkeypatch, newest_day, *, held: bool):
    ml_swing = _stub_ml_swing_inputs(monkeypatch)
    strat = _strategy(db, name=f"m3_253_{newest_day}_{held}")
    inst = _instrument(db, f"M3R{newest_day:%m%d}{'H' if held else 'N'}")
    for i in range(BARS):
        day = newest_day - timedelta(days=BARS - 1 - i)
        close = 100.0 + 0.01 * i + (0.2 if i % 2 else 0.0)
        db.add(
            Candle(
                instrument_id=inst.id,
                interval="day",
                ts=datetime(day.year, day.month, day.day, tzinfo=IST),
                open=close,
                high=close + 1,
                low=close - 1,
                close=close,
                volume=250_000,
            )
        )
    db.commit()

    real = ml_swing.MLSwingStrategy(strat)
    original = real.evaluate
    seen: list = []

    def spy(df, instrument, db_):
        decision = original(df, instrument, db_)
        seen.append(decision.signal if decision is not None else None)
        return decision

    handed: list = []
    monkeypatch.setattr(real, "evaluate", spy, raising=False)
    monkeypatch.setattr(engine, "get_strategy", lambda s: real)
    monkeypatch.setattr(engine, "eligible_instruments", lambda d, s: [inst])
    monkeypatch.setattr(
        engine, "process_decision", lambda d, s, i, dec, **kw: handed.append(dec.signal) or None
    )
    monkeypatch.setattr(engine, "_buy_slot_budget", lambda d, s, m: 5)
    monkeypatch.setattr(engine, "_held_instrument_ids", lambda d, s: {inst.id} if held else set())
    result = engine.run_strategy(db, strat, now=SCAN_NOW)
    return result, seen, handed


def test_253_control_the_real_strategy_buys_through_the_scan_on_a_fresh_bar(db_session, monkeypatch):
    result, seen, handed = _scan_real_ml_swing(
        db_session, monkeypatch, last_closed_trading_day(SCAN_NOW), held=False
    )
    assert seen == ["BUY"] and handed == ["BUY"] and result.skipped == []


def test_253_a_stale_bar_never_reaches_the_real_strategy_for_a_stock_not_held(db_session, monkeypatch):
    stale = last_closed_trading_day(SCAN_NOW) - timedelta(days=12)
    result, seen, handed = _scan_real_ml_swing(db_session, monkeypatch, stale, held=False)
    assert seen == []  # evaluate() was never called
    assert handed == [] and result.signals_generated == 0 and result.buys == 0
    assert len(result.skipped) == 1


def test_253_a_stale_bar_on_a_held_stock_drops_the_real_strategys_buy(db_session, monkeypatch):
    stale = last_closed_trading_day(SCAN_NOW) - timedelta(days=12)
    result, seen, handed = _scan_real_ml_swing(db_session, monkeypatch, stale, held=True)
    assert seen == [
        "BUY"
    ]  # the strategy on its own still says BUY (the strict xfail in test_no_trade_missing_risk)
    assert handed == [] and result.buys == 0  # but the scan lets only a model exit through
    assert len(result.skipped) == 1 and "only a model exit" in result.skipped[0]


# ------------------------------------------------------------------ #261: saved checks as a member sees them

RUN_ID = "m3-261"
MONEY = "Account room ₹12,345 below minimum"
CHECKS = [
    {
        "check": "data_quality",
        "required": True,
        "state": "PASS",
        "module": "M01",
        "mode": "on",
        "reason_code": None,
        "reason": None,
        "inputs_as_of": None,
        "value": None,
    },
    {
        "check": "similar_cases",
        "required": False,
        "state": "UNAVAILABLE",
        "module": "M05",
        "mode": "on",
        "reason_code": "no_history",
        "reason": "no similar cases found m3",
        "inputs_as_of": None,
        "value": None,
    },
    {
        "check": "risk_gate",
        "required": True,
        "state": "BLOCK",
        "module": "M07",
        "mode": "on",
        "reason_code": "room",
        "reason": MONEY,
        "inputs_as_of": None,
        "value": 12345,
    },
]


@pytest.fixture()
def saved_run(db_session, monkeypatch):
    monkeypatch.setattr(settings, "BRAIN_ENABLED", True)  # switched off, the API answers 404 before any check
    db_session.add(
        BrainRun(
            id=RUN_ID,
            kind="nightly",
            as_of=SCAN_NOW,
            book="paper",
            live=True,
            status="done",
            banner_mode="NORMAL",
        )
    )
    db_session.flush()
    db_session.add(
        BrainDecision(
            run_id=RUN_ID,
            symbol="M3CHK",
            kind="idea",
            word="WATCH",
            reasons=[],
            confidence=0.6,
            checks=CHECKS,
        )
    )
    db_session.commit()
    return RUN_ID


def _member(db, plan: str) -> dict[str, str]:
    user = User(username=f"m3-261-{plan}", hashed_password="x", is_active=True, role="member", plan=plan)
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id})}"}


def _checks(body: dict) -> list:
    return next(d for d in body["decisions"] if d["symbol"] == "M3CHK")["checks"]


@pytest.mark.parametrize("plans_on", [False, True])
def test_261_a_member_gets_name_state_and_required_only_and_never_the_account_check(
    client, db_session, saved_run, plans_on
):
    set_plans_enabled(db_session, plans_on)
    r = client.get(f"/api/v1/brain/runs/{saved_run}", headers=_member(db_session, "pro"))
    assert r.status_code == 200, r.text
    assert _checks(r.json()) == [
        {"check": "data_quality", "state": "PASS", "required": True},
        {"check": "similar_cases", "state": "UNAVAILABLE", "required": False},
    ]
    for leaked in ("risk_gate", "12,345", "12345", "no similar cases found m3", "reason_code"):
        assert leaked not in r.text, leaked


def test_261_the_owner_gets_the_account_check_but_still_no_reason_text_or_value(
    client, db_session, saved_run
):
    r = client.get(f"/api/v1/brain/runs/{saved_run}", headers={"X-API-Key": "test-api-key"})
    assert r.status_code == 200, r.text
    checks = _checks(r.json())
    assert [c["check"] for c in checks] == ["data_quality", "similar_cases", "risk_gate"]
    assert all(set(c) == {"check", "state", "required"} for c in checks)
    assert "12,345" not in repr(checks)
