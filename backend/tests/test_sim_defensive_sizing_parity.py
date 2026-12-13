"""E-e: pins the DEFENSIVE sizing in the paper simulation (halve, but never below the minimum position:
owner option C, 13 Dec 2026), and that it agrees with the live Brain's risk
gate (M07). It changes nothing and documents what is (see docs/design/m3-sizing-simulation.md, #776).

The simulation sizes a buy with `brain/portfolio_sim.entry_budget` (1% risk at the stop, the ladder's
single-stock cap, half in DEFENSIVE but at least the minimum) and refuses it below the ladder's minimum
position (`simulation/ledger.py`). M07 does the same through v1's `check_entry` and its allocator. If the
two ever disagree on whether an idea can be bought, a paper result stops meaning what the live Brain would
have done. Fictional accounts only; no database."""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

import pytest

from swing_trade_ml.brain import portfolio_sim
from swing_trade_ml.services.costs import apply_slippage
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
        (100_000, 25_000.0, 15_000.0),  # cap 25%; half (12,500) is below the 15,000 minimum: kept at it
        (300_000, 53_530.0, 26_928.0),  # cap 17.8%; half (26,765) kept at the 26,928 minimum
        (500_000, 72_577.0, 36_289.0),  # cap 14.5%
        (900_000, 96_177.0, 48_089.0),  # a fictional round-number account: cap 10.69%
        (2_000_000, 169_741.0, 84_870.0),  # cap 8.5%
    ],
)
def test_todays_budget_for_one_new_position_normal_and_defensive(equity, normal, defensive):
    assert _sim_budget(equity, "NORMAL") == pytest.approx(normal, abs=1.0)
    assert _sim_budget(equity, "DEFENSIVE") == pytest.approx(defensive, abs=1.0)
    half = _sim_budget(equity, "NORMAL") * FACTOR
    assert _sim_budget(equity, "DEFENSIVE") == pytest.approx(max(half, limits_for(equity).min_position_inr))
    assert _sim_budget(equity, "DEFENSIVE") <= _sim_budget(equity, "NORMAL")


@pytest.mark.parametrize("equity", [100_000, 300_000, 500_000, 900_000, 2_000_000])
@pytest.mark.parametrize("mode", ["NORMAL", "DEFENSIVE"])
def test_the_simulation_and_the_live_risk_gate_agree_on_whether_a_buy_is_possible(live, equity, mode):
    """Cheap share (Rs 150) so whole-share rounding cannot move either answer; empty book; regime normal."""
    sim_can_buy = _sim_budget(equity, mode) >= limits_for(equity).min_position_inr
    scenario = live.Scenario(equity, mode, "normal", 0, 0.0, 150.0)
    assert live.outcome(scenario)["pass"] is sim_can_buy


def test_a_defensive_buy_is_possible_wherever_a_normal_one_is():
    """Before option C a DEFENSIVE buy was impossible below about Rs 3 lakh; halving now stops at the min."""
    for equity in (10_000, 100_000, 250_000, 300_000):
        floor = limits_for(equity).min_position_inr
        assert (_sim_budget(equity, "DEFENSIVE") >= floor) is (_sim_budget(equity, "NORMAL") >= floor)


# --- the buy the simulations actually make, in whole shares after slippage (#969 review) -------------------
# A floor-sized DEFENSIVE buy is worth the minimum position. Buying the rupee minimum and rounding the shares
# down after slippage always lands just under it, so the simulations refused buys that M07 approves. M07 buys
# the fewest whole shares worth at least the minimum, provided they fit the room left after every cap.


def _floor_shares(equity: float, price: float) -> tuple[int, float]:
    fill = apply_slippage(price, "BUY")
    return math.ceil(limits_for(equity).min_position_inr / fill), fill


@pytest.mark.parametrize(
    ("equity", "price"), [(100_000, 150.0), (100_000, 333.0), (300_000, 150.0), (250_000, 777.0)]
)
def test_the_book_buys_the_whole_shares_worth_the_minimum_where_m07_does(live, equity, price):
    book = portfolio_sim.Book({}, capital=equity)
    why, qty, fill = book.refusal("AAA", None, price, "DEFENSIVE", limits_for(equity), cash=book.cash)
    need, _ = _floor_shares(equity, price)
    assert (why, qty) == (None, need)
    assert qty * fill >= limits_for(equity).min_position_inr > (qty - 1) * fill
    assert live.outcome(live.Scenario(equity, "DEFENSIVE", "normal", 0, 0.0, price))["pass"] is True


def test_the_book_refuses_when_the_whole_shares_do_not_fit_the_cash_room():
    equity, price = 100_000, 333.0
    lim = limits_for(equity)
    need, fill = _floor_shares(equity, price)  # 46 shares, about Rs 15,326
    book = portfolio_sim.Book({}, capital=equity)
    short = lim.cash_floor_inr + lim.min_position_inr + 100.0  # room above the minimum, below 46 shares
    assert lim.min_position_inr < short - lim.cash_floor_inr < need * fill
    assert book.refusal("AAA", None, price, "DEFENSIVE", lim, cash=short)[:2] == ("too_small_or_no_cash", 0)
    enough = lim.cash_floor_inr + need * fill + 100.0  # the 46 shares and their charges fit
    assert book.refusal("AAA", None, price, "DEFENSIVE", lim, cash=enough)[:2] == (None, need)


def test_the_book_keeps_plain_halving_above_the_minimum():
    equity, price = 900_000, 150.0
    book = portfolio_sim.Book({}, capital=equity)
    why, qty, fill = book.refusal("AAA", None, price, "DEFENSIVE", limits_for(equity), cash=book.cash)
    assert why is None and qty == math.floor(_sim_budget(equity, "DEFENSIVE") / fill)


def _stepper(balance: float, price: float):
    from swing_trade_ml.simulation.ledger import PortfolioStepper
    from test_simulation_ledger import RULES, SESSIONS, _flat_world, pick, spec

    stepper = PortfolioStepper(spec(balance=balance), SESSIONS[:6], _flat_world("AAA", price=price), RULES)
    stepper.step((), "", None)
    return stepper, pick("AAA")


@pytest.mark.parametrize(("equity", "price"), [(100_000, 150.0), (100_000, 333.0), (300_000, 150.0)])
def test_the_ledger_executes_the_whole_shares_worth_the_minimum(equity, price):
    stepper, cand = _stepper(equity, price)
    need, _ = _floor_shares(equity, price)
    assert stepper.refusal(cand, stepper.cash, "DEFENSIVE") == (None, need)
    record = stepper.step([cand], stepper.last_session, "DEFENSIVE")
    (bought,) = record.fills
    assert bought.qty == need and record.blocks == ()


def test_the_ledger_refuses_when_the_whole_shares_do_not_fit_the_cash_room():
    equity, price = 100_000, 333.0
    lim = limits_for(equity)
    need, fill = _floor_shares(equity, price)
    stepper, cand = _stepper(equity, price)
    why, qty = stepper.refusal(cand, lim.cash_floor_inr + lim.min_position_inr + 100.0, "DEFENSIVE")
    assert why is not None and qty == 0
    assert stepper.refusal(cand, lim.cash_floor_inr + need * fill + 100.0, "DEFENSIVE") == (None, need)
