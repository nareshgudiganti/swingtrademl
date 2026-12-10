"""E-e: pins TODAY's DEFENSIVE sizing in the paper simulation, and that it agrees with the live Brain's risk
gate (M07). It changes nothing and documents what is (see docs/design/m3-sizing-simulation.md, #776).

The simulation sizes a buy with `brain/portfolio_sim.entry_budget` (1% risk at the stop, the ladder's
single-stock cap, half in DEFENSIVE) and refuses it below the ladder's minimum position
(`simulation/ledger.py`). M07 does the same through v1's `check_entry` and its allocator. If the two ever
disagree on whether an idea can be bought, a paper result stops meaning what the live Brain would have done.
Fictional accounts only; no database."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from swing_trade_ml.brain import portfolio_sim
from swing_trade_ml.services.limits import limits_for

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "analysis" / "m3_sizing_simulation.py"
FACTOR = portfolio_sim.DEFENSIVE_SIZE_FACTOR


@pytest.fixture(scope="module")
def live():
    spec = importlib.util.spec_from_file_location("m3_sizing_simulation_e_e", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _sim_budget(equity: float, mode: str) -> float:
    """What the simulation lets one new position take on an empty book (nothing held, all cash free)."""
    return portfolio_sim.entry_budget(equity, equity, limits_for(equity), mode, 0.0)


def test_the_constants_are_the_live_gates_constants():
    from swing_trade_ml.brain.modules.m07_risk import module as m07

    assert portfolio_sim.DEFENSIVE_SIZE_FACTOR == m07.DEFENSIVE_SIZE_FACTOR == 0.5
    assert portfolio_sim.DEFENSIVE_MAX_NEW == m07.DEFENSIVE_MAX_NEW == 2
    assert portfolio_sim.RISK_PER_TRADE == 0.01


@pytest.mark.parametrize(
    ("equity", "normal", "defensive"),
    [
        (100_000, 25_000.0, 12_500.0),  # single-stock cap 25% = the 1%/4% risk size
        (300_000, 53_530.0, 26_765.0),  # cap 17.8%
        (500_000, 72_577.0, 36_289.0),  # cap 14.5%
        (900_000, 96_177.0, 48_089.0),  # a fictional round-number account: cap 10.69%
        (2_000_000, 169_741.0, 84_870.0),  # cap 8.5%
    ],
)
def test_todays_budget_for_one_new_position_normal_and_defensive(equity, normal, defensive):
    assert _sim_budget(equity, "NORMAL") == pytest.approx(normal, abs=1.0)
    assert _sim_budget(equity, "DEFENSIVE") == pytest.approx(defensive, abs=1.0)
    assert _sim_budget(equity, "DEFENSIVE") == pytest.approx(_sim_budget(equity, "NORMAL") * FACTOR)


@pytest.mark.parametrize("equity", [100_000, 300_000, 500_000, 900_000, 2_000_000])
@pytest.mark.parametrize("mode", ["NORMAL", "DEFENSIVE"])
def test_the_simulation_and_the_live_risk_gate_agree_on_whether_a_buy_is_possible(live, equity, mode):
    """Cheap share (Rs 150) so whole-share rounding cannot move either answer; empty book; regime normal."""
    sim_can_buy = _sim_budget(equity, mode) >= limits_for(equity).min_position_inr
    scenario = live.Scenario(equity, mode, "normal", 0, 0.0, 150.0)
    assert live.outcome(scenario)["pass"] is sim_can_buy


def test_a_defensive_buy_is_impossible_below_about_three_lakh_in_both():
    below = 250_000
    assert _sim_budget(below, "DEFENSIVE") < limits_for(below).min_position_inr
    assert _sim_budget(below, "NORMAL") >= limits_for(below).min_position_inr  # NORMAL can still buy
