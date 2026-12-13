# ruff: noqa: E501
"""M3 characterization: documents the behaviour of the Brain's sizing path. It changes nothing.

Updated 13 Dec 2026 for owner option C (halve in DEFENSIVE, but never below the minimum position): the fixed_amount
deadlock below is gone, and small accounts can buy at the minimum on a DEFENSIVE day.

If one of these fails, a sizing, limit or DEFENSIVE rule changed: that needs the owner and `review-risk`, and the
design note docs/design/m3-sizing-simulation.md must be updated. No database is used (reads are faked by the
analysis script); the numbers are fictional except the account size, which mirrors the 8 Dec 2026 reading.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "analysis" / "m3_sizing_simulation.py"


@pytest.fixture(scope="module")
def sim():
    spec = importlib.util.spec_from_file_location("m3_sizing_simulation", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


def _prod_like(sim, banner, sizing):
    _s, account, verdicts, approved, hist, _ = sim.prod_like(banner, sizing)
    return account, verdicts, approved, dict(hist)


def test_risk_based_defensive_run_approves_only_two_of_71_and_refuses_the_rest_by_the_two_idea_cap(sim):
    account, _verdicts, approved, hist = _prod_like(sim, "DEFENSIVE", "risk_based")
    assert round(account.min_position_inr) == 39_703
    assert len(approved) == 2
    assert hist == {
        "DEFENSIVE_LIMIT": 69
    }  # 71 ideas - 2 = the "69 refused" seen on 8 Dec, and it is not a size rule


def test_fixed_amount_defensive_run_approves_the_two_strongest_at_the_minimum_position(sim):
    # Before option C: 0 approved, all 71 refused DEFENSIVE_SIZE (half of an order sized at the minimum).
    _account, verdicts, approved, hist = _prod_like(sim, "DEFENSIVE", "fixed_amount")
    assert len(approved) == 2 and hist == {"DEFENSIVE_LIMIT": 69}
    assert all(39_703 <= v.amount_inr < 41_000 for v in verdicts if v.allowed)  # kept AT the floor, not halved


def test_fixed_amount_normal_run_passes_at_about_the_minimum_position(sim):
    s = sim.Scenario(973_058, "NORMAL", "normal", 5, 179_546 / 973_058, 800.0, sizing="fixed_amount")
    out = sim.outcome(s)
    assert out["pass"] is True
    assert 39_703 <= out["amount"] < 41_000  # v1 sizes it AT the floor, so there is no room to halve


def test_fixed_amount_defensive_passes_at_the_minimum_at_every_account_size(sim):
    for pv in (500_000, 973_058, 5_000_000, 50_000_000):
        s = sim.Scenario(pv, "DEFENSIVE", "normal", 0, 0.0, 800.0, sizing="fixed_amount")
        normal = sim.outcome(sim.Scenario(pv, "NORMAL", "normal", 0, 0.0, 800.0, sizing="fixed_amount"))
        out = sim.outcome(s)
        assert out["pass"] is True, pv
        assert out["amount"] <= normal["amount"], pv  # never bigger than the NORMAL-day order


def test_risk_based_defensive_small_account_buys_at_the_minimum_and_prod_size_still_halves(sim):
    small = sim.outcome(sim.Scenario(300_000, "DEFENSIVE", "normal", 0, 0.0, 800.0))
    prod = sim.outcome(sim.Scenario(973_058, "DEFENSIVE", "normal", 5, 179_546 / 973_058, 800.0))
    assert small["pass"] is True and 26_928 <= small["amount"] < 26_928 + 800.0  # was refused before option C
    assert prod["pass"] is True and 48_000 < prod["amount"] < 50_000  # half of the 10.18% single-stock cap
