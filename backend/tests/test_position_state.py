"""C4: the position state reads the position's own stored stop and target (services/position_state.py).

The cases live in tests/fixtures/position_state_cases.json and are shared with the frontend test
(frontend/src/trademind/pages/positionState.test.ts), so the two sides cannot drift apart.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from swing_trade_ml.core.enums import ExitReason
from swing_trade_ml.services import position_state as ps
from swing_trade_ml.services.execution import exit_reason_for

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "position_state_cases.json").read_text("utf-8"))
CASES = FIXTURE["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_shared_cases(case):
    out = ps.compute(
        entry_price=case["entry_price"],
        price=case["price"],
        stop_loss=case["stop_loss"],
        take_profit=case["take_profit"],
        watch=case["watch"],
    )
    assert out["state"] == case["expected_state"]
    assert (out["stop_basis"], out["target_basis"]) == (case["stop_basis"], case["target_basis"])
    assert out == case["expected"], "the frontend test reads this same expected answer"
    assert out["state"] in ps.STATES


def test_every_state_but_no_price_is_covered_by_the_shared_cases():
    covered = {c["expected_state"] for c in CASES}
    assert covered == set(ps.STATES) - {"no_price"}


def test_an_unpriced_position_is_no_price_never_hold():
    unpriced = FIXTURE["unpriced"]
    out = ps.compute(
        entry_price=unpriced["entry_price"],
        price=None,
        stop_loss=unpriced["stop_loss"],
        take_profit=unpriced["take_profit"],
    )
    assert out["state"] == "no_price" and out == unpriced["expected"]
    zero = ps.compute(entry_price=100, price=0, stop_loss=96, take_profit=108)
    assert zero["state"] == "no_price"


def test_the_levels_are_the_stored_ones_as_percent_of_entry():
    out = ps.compute(entry_price=100, price=99, stop_loss=97.4, take_profit=112)
    assert (out["stop_pct"], out["target_pct"], out["stop_price"], out["target_price"]) == (
        -2.6,
        12.0,
        97.4,
        112.0,
    )
    assert out["half_pct"] == 5.0 and out["half_price"] == 105.0


def test_without_a_stored_stop_the_plan_levels_are_used_and_said_so():
    out = ps.compute(entry_price=100, price=99, stop_loss=None, take_profit=None)
    assert (out["stop_pct"], out["half_pct"], out["target_pct"]) == (-4.0, 5.0, 8.0)
    assert (out["stop_basis"], out["target_basis"]) == ("plan", "plan")
    assert ps.compute(entry_price=100, price=99, stop_loss=0, take_profit=-1)["stop_basis"] == "plan"


@pytest.mark.parametrize(
    "case", [c for c in CASES if c["stop_loss"] and c["take_profit"]], ids=lambda c: c["name"]
)
def test_the_screen_and_the_sweep_agree_on_a_full_exit(case):
    """exit_reason_for is what the sweep acts on: stop and target are 'reached' on the screen exactly when it
    would sell the whole position (the time stop is a separate rule and not part of this state)."""
    position = SimpleNamespace(stop_loss=case["stop_loss"], take_profit=case["take_profit"], entry_at=None)
    policy = SimpleNamespace(time_stop_days=10**6)
    from datetime import UTC, datetime

    position.entry_at = datetime.now(UTC)
    reason = exit_reason_for(position, case["price"], policy, datetime.now(UTC))
    out = ps.compute(
        entry_price=case["entry_price"],
        price=case["price"],
        stop_loss=case["stop_loss"],
        take_profit=case["take_profit"],
    )
    if reason == ExitReason.STOP_LOSS_HIT:
        assert out["state"] == "stop"
    elif reason == ExitReason.TARGET_HIT:
        assert out["state"] == "target"
    else:
        assert out["state"] not in ("stop", "target")


# --- the endpoint -----------------------------------------------------------------------------------------


def test_the_detailed_positions_carry_the_state_from_the_stored_stop(client, db_session, monkeypatch):
    """A tester position with an ATR-style stop at -2.6% reads "stop" at -3% (the old screen said Hold)."""
    from swing_trade_ml.core.config import settings
    from swing_trade_ml.db.models.trading import Position
    from test_held_read import HEADERS, _tester_position

    monkeypatch.setattr(settings, "PAPER_TESTER_ENABLED", True)
    monkeypatch.setattr(settings, "PAPER_TESTER_STARTING_CAPITAL", 1_000_000.0)
    monkeypatch.setattr(settings, "TRADING_MODE", "paper")
    pos = _tester_position(db_session, "C4API", 990_204)
    pos: Position
    pos.stop_loss = round(pos.entry_price * 0.974, 2)
    pos.take_profit = round(pos.entry_price * 1.12, 2)
    pos.current_price = round(pos.entry_price * 0.97, 2)  # -3%: past its own stop
    db_session.flush()

    rows = client.get("/api/v1/portfolio/positions/detailed?book=tester", headers=HEADERS).json()
    row = next(r for r in rows if r["symbol"] == "C4API")
    state = row["position_state"]
    assert state["state"] == "stop" and state["stop_basis"] == "stored" and state["target_basis"] == "stored"
    assert state["stop_pct"] == -2.6 and state["target_pct"] == 12.0
    # nothing was written: the stored levels are exactly what they were
    db_session.expire_all()
    again = db_session.get(Position, pos.id)
    assert (again.stop_loss, again.take_profit) == (pos.stop_loss, pos.take_profit)


def test_a_position_without_a_stored_stop_is_judged_on_plan_levels_and_says_so(
    client, db_session, monkeypatch
):
    from swing_trade_ml.core.config import settings
    from test_held_read import HEADERS, _tester_position

    monkeypatch.setattr(settings, "PAPER_TESTER_ENABLED", True)
    monkeypatch.setattr(settings, "PAPER_TESTER_STARTING_CAPITAL", 1_000_000.0)
    monkeypatch.setattr(settings, "TRADING_MODE", "paper")
    pos = _tester_position(db_session, "C4PLAN", 990_205)
    pos.stop_loss = None
    pos.take_profit = None
    pos.current_price = round(pos.entry_price * 0.99, 2)
    db_session.flush()

    rows = client.get("/api/v1/portfolio/positions/detailed?book=tester", headers=HEADERS).json()
    state = next(r for r in rows if r["symbol"] == "C4PLAN")["position_state"]
    assert state["state"] == "hold" and state["stop_basis"] == "plan" and state["stop_pct"] == -4.0
