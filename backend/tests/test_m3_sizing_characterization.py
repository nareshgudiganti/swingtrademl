# ruff: noqa: E501
"""M3 characterization: documents TODAY's behaviour of the Brain's sizing path. It changes nothing.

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


def test_fixed_amount_defensive_run_refuses_every_idea_because_the_halved_size_is_below_the_minimum(sim):
    _account, verdicts, approved, hist = _prod_like(sim, "DEFENSIVE", "fixed_amount")
    assert approved == []
    assert hist == {"DEFENSIVE_SIZE": 71}
    assert all(v.amount_inr < 39_703 for v in verdicts)  # roughly half of the minimum position


def test_fixed_amount_normal_run_passes_at_about_the_minimum_position(sim):
    s = sim.Scenario(973_058, "NORMAL", "normal", 5, 179_546 / 973_058, 800.0, sizing="fixed_amount")
    out = sim.outcome(s)
    assert out["pass"] is True
    assert 39_703 <= out["amount"] < 41_000  # v1 sizes it AT the floor, so there is no room to halve


def test_fixed_amount_defensive_never_passes_even_with_an_empty_book_and_a_very_large_account(sim):
    for pv in (500_000, 973_058, 5_000_000, 50_000_000):
        s = sim.Scenario(pv, "DEFENSIVE", "normal", 0, 0.0, 800.0, sizing="fixed_amount")
        assert sim.outcome(s)["pass"] is False, pv


def test_risk_based_defensive_needs_roughly_three_lakh_or_more(sim):
    small = sim.outcome(sim.Scenario(300_000, "DEFENSIVE", "normal", 0, 0.0, 800.0))
    prod = sim.outcome(sim.Scenario(973_058, "DEFENSIVE", "normal", 5, 179_546 / 973_058, 800.0))
    assert small["pass"] is False and small["rule"] == "DEFENSIVE_SIZE"
    assert prod["pass"] is True and 48_000 < prod["amount"] < 50_000  # half of the 10.18% single-stock cap
