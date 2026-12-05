"""#284 the validation account (syn-100) runs the setup-19 persona under the Brain's locked plan. A small
deterministic fixture walks it through a refused pick, a buy at the next open, a half-out and a final exit,
so the whole lifecycle of the validation path is exercised once. Pure: no database, no clock."""

from __future__ import annotations

import pytest

from swing_trade_ml.services.costs import apply_slippage
from swing_trade_ml.simulation import identity
from swing_trade_ml.simulation.cohorts import build_matrix
from swing_trade_ml.simulation.identity import Policy
from swing_trade_ml.simulation.ledger import Bar, Candidate, run_portfolio
from swing_trade_ml.simulation.rules import TradingRules

SESSIONS = tuple(f"2026-12-{day:02d}" for day in range(1, 31))
AAA = 5001  # stable synthetic security id, display symbol only


def validation_spec():
    (spec,) = [s for s in build_matrix() if not s.counts_in_comparison]
    return spec


def test_validation_uses_setup_19():
    assert identity.VALIDATION_USES_SETUP == "setup-19"
    spec = validation_spec()
    assert spec.setup_key == "setup-19"
    assert (spec.balance_inr, spec.start_offset) == (1_000_000, 0)
    assert spec.policy is Policy.BRAIN_FILTERED
    assert spec.counts_in_comparison is False


def test_validation_lifecycle_on_fixture():
    rules = TradingRules.brain_plan()
    fill = apply_slippage(100.0, "BUY")
    bars = {
        AAA: dict(
            zip(
                SESSIONS[:4],
                [
                    Bar(100, 100, 100, 100),  # 0: decided at the close
                    Bar(100, 100, 100, 100),  # 1: bought at this open
                    Bar(101, fill * 1.06, 100, 104),  # 2: touches +5% only: half out
                    Bar(104, fill * 1.09, 103, 108),  # 3: touches +8%: the rest at target
                ],
                strict=True,
            )
        )
    }
    pick = Candidate(AAA, "AAA", 0.9, "sector-AAA")
    decisions = {SESSIONS[0]: [pick], SESSIONS[1]: [pick]}  # the second pick finds AAA already bought
    ledger = run_portfolio(validation_spec(), SESSIONS[:4], bars, decisions, rules)

    assert ledger.records[0].fills == () and ledger.records[0].exits == ()
    (buy,) = ledger.records[1].fills
    assert buy.price == pytest.approx(fill) and buy.security_id == AAA
    (block,) = ledger.records[2].blocks  # the pick decided at session 1 is acted on at the open of 2
    assert (block.security_id, block.reason) == (AAA, "already_held")
    (half,) = ledger.records[2].exits
    assert (half.reason, half.qty) == ("half_out", buy.qty // 2)
    assert half.price == pytest.approx(fill * 1.05)
    (final,) = ledger.records[3].exits
    assert (final.reason, final.qty) == ("target", buy.qty - buy.qty // 2)
    assert final.price == pytest.approx(fill * 1.08)
    assert ledger.records[3].positions == ()
