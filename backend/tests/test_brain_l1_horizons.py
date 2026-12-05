"""#697 L1: one shared decision engine judges each horizon on its own evidence and its own policy.

Synthetic opinions only. A horizon decides only when its model matches that horizon's rule, the horizon is
open and the exact model is on the validated list; otherwise it says why (missing / incompatible /
research only / not validated). Nothing is averaged or borrowed from another horizon.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from brain_fakes import (
    FakeReader,
    allow_all_risk_gate,
    fresh_quality,
    make_module,
    normal_market_judge,
    registry,
    request,
)
from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.module import Mode, Step
from swing_trade_ml.brain.modules.m08_decide.module import DecisionEngine
from swing_trade_ml.brain.runner import execute
from swing_trade_ml.core import research_config

RULES = {5: (0.02, 0.04), 10: (0.06, 0.035), 15: (0.08, 0.04)}


def opinion(horizon, score=0.9, **changes) -> c.Opinion:
    target, stop = RULES.get(horizon, (0.08, 0.04))
    values = {
        "source": "model",
        "symbol": "ABC",
        "stance": 0.8,
        "confidence": 0.8,
        "reasons": (f"{horizon}-session score.",),
        "probability": score,
        "threshold": 0.6,
        "horizon_days": horizon,
        "model_id": horizon,
        "model_name": f"m{horizon}",
        "model_version": "v1",
        "label_kind": "barrier",
        "target_pct": target,
        "stop_pct": stop,
    }
    return c.Opinion(**{**values, **changes})


def entry(horizon, **changes) -> research_config.ValidatedModel:
    target, stop = RULES[horizon]
    values = {
        "model_name": f"m{horizon}",
        "model_version": "v1",
        "model_id": horizon,
        "horizon_days": horizon,
        "label_kind": "barrier",
        "target_pct": target,
        "stop_pct": stop,
        "policy_code": f"h{horizon}-policy-v1",
        "evidence_path": "synthetic",
        "evidence_sha256": "0" * 64,
        "approved_on": "2026-12-05",
    }
    return research_config.ValidatedModel(**{**values, **changes})


@pytest.fixture()
def validated(monkeypatch):
    """Synthetic only: pretend these exact models are validated and no horizon is research-only."""

    def use(*entries, research_only=False):
        monkeypatch.setattr(research_config, "VALIDATED_MODELS_V1", tuple(entries))
        if not research_only:
            monkeypatch.setattr(research_config, "is_research_only", lambda h, version=None: False)

    return use


def run(*opinions, multi=True, extra=(), modes=None, halted=False):
    source = make_module(
        "M99",
        Step.REASON,
        writes=("Opinion@1",),
        run=lambda view: c.Contribution(opinions=tuple(opinions)),
    )
    reg = registry(
        fresh_quality(), normal_market_judge(), source, allow_all_risk_gate(), DecisionEngine, *extra
    )
    req = replace(request(universe=("ABC",)), multi_horizon=multi)
    return execute(req, FakeReader(symbols=("ABC",), halted=halted), reg, modes or {})


def states(ctx) -> dict[int, str]:
    return {h: d.state for (_, h), d in sorted(ctx.horizon_decisions.items())}


def test_each_matching_horizon_decides_under_its_own_policy(validated):
    validated(entry(5), entry(10), entry(15))
    ctx = run(opinion(5, 0.85), opinion(10, 0.95), opinion(15, 0.30))
    got = {h: ctx.horizon_decisions["ABC", h] for h in (5, 10, 15)}
    assert states(ctx) == {5: "decided", 10: "decided", 15: "decided"}
    assert [got[h].decision.word for h in got] == ["TRADE", "TRADE", "WAIT"]
    assert [got[h].policy_code for h in got] == ["h5-policy-v1", "h10-policy-v1", "h15-policy-v1"]
    assert [got[h].decision.horizon_days for h in got] == [5, 10, 15]
    assert (got[5].decision.target, got[5].decision.stop) == (102.0, 96.0)
    assert (got[10].decision.target, got[10].decision.stop) == (106.0, 96.5)
    assert "(-3.5%)" not in got[5].decision.reasons[-1] and "-3.5%" in " ".join(got[10].decision.reasons)
    assert [got[h].score for h in got] == [0.85, 0.95, 0.30]  # never averaged
    assert [got[h].model_name for h in got] == ["m5", "m10", "m15"]
    # Research records are never sized: the risk gate sizes on the experiment's stop only.
    assert {got[h].decision.qty for h in got} == {0}


def test_the_horizon_policys_score_level_still_applies(validated):
    validated(entry(5))
    ctx = run(opinion(5, 0.70))  # above the model's buy level 0.60, below the policy's 0.80
    assert ctx.horizon_decisions["ABC", 5].decision.word is c.IdeaWord.WATCH


def test_missing_horizons_are_said_and_never_borrow(validated):
    validated(entry(5), entry(10), entry(15))
    ctx = run(opinion(5))
    assert states(ctx) == {5: "decided", 10: "missing", 15: "missing"}
    assert ctx.horizon_decisions["ABC", 10].score is None
    assert ctx.horizon_decisions["ABC", 10].decision is None


def test_an_unknown_horizon_counts_for_none(validated):
    validated(entry(15))
    ctx = run(opinion(None))
    assert states(ctx) == {5: "missing", 10: "missing", 15: "missing"}
    assert "without a recorded horizon" in ctx.horizon_decisions["ABC", 15].reason


@pytest.mark.parametrize(
    "changes",
    [
        {"label_kind": "endpoint"},
        {"label_kind": None},
        {"target_pct": 0.05},
        {"target_pct": None},
        {"stop_pct": None},
        {"stop_pct": 0.04},
        {"model_version": None},
    ],
)
def test_a_model_that_does_not_match_the_rule_is_incompatible(validated, changes):
    validated(entry(10))
    ctx = run(opinion(10, **changes))
    assert states(ctx)[10] == "incompatible"
    assert ctx.horizon_decisions["ABC", 10].decision is None


@pytest.mark.parametrize(
    "entries",
    [(), (entry(10, model_version="v2"),), (entry(10, model_id=99),), (entry(10, policy_code="old"),)],
)
def test_a_model_not_on_the_validated_list_is_unvalidated(validated, entries):
    validated(*entries)
    assert states(run(opinion(10)))[10] == "unvalidated"


def test_a_combined_score_is_never_validated(validated):
    validated(entry(15))
    assert states(run(opinion(15, source="combined", calibrated=True, evidence="e")))[15] == "unvalidated"


def test_today_10d_and_15d_are_research_only_and_nothing_is_validated():
    ctx = run(opinion(5), opinion(10), opinion(15))
    assert states(ctx) == {5: "unvalidated", 10: "research_only", 15: "research_only"}


def test_switch_off_makes_no_horizon_records(validated):
    validated(entry(5))
    on, off = run(opinion(5), opinion(10)), run(opinion(5), opinion(10), multi=False)
    assert off.horizon_decisions == {}
    assert off.decisions == on.decisions
    assert off.banner == on.banner
    assert off.verdicts == on.verdicts


def test_the_constitution_holds_horizon_trades_too(validated):
    validated(entry(5))
    ctx = run(opinion(5), halted=True)
    assert ctx.horizon_decisions["ABC", 5].decision.word is c.IdeaWord.WATCH


def test_without_the_decision_rules_every_horizon_is_missing(validated):
    validated(entry(5))
    ctx = run(opinion(5), modes={"M08": Mode.OFF})
    assert states(ctx) == {5: "missing", 10: "missing", 15: "missing"}


def test_a_broken_horizon_pass_never_changes_the_experiment(validated, monkeypatch):
    from swing_trade_ml.brain import horizon_judge

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(horizon_judge, "judge_horizons", boom)
    ctx = run(opinion(5))
    assert ctx.decisions == run(opinion(5), multi=False).decisions
    assert states(ctx) == {5: "missing", 10: "missing", 15: "missing"}


def test_only_the_decide_step_may_write_horizon_decisions():
    forged = c.HorizonDecision(symbol="ABC", horizon=5, state="missing", reason="x")
    bad = make_module(
        "M98",
        Step.REASON,
        writes=("HorizonDecision@1",),
        run=lambda view: c.Contribution(horizon_decisions=(forged,)),
    )
    ctx = run(extra=(bad,))
    assert any(e.module_id == "M98" and e.status == "rejected" for e in ctx.trace)


def _gate(allowed: bool, note: str = ""):
    def judge(view):
        verdict = c.RiskVerdict(symbol="ABC", allowed=allowed, max_qty=5, reason="No room.", note=note)
        return c.Contribution(verdicts=(verdict,))

    return make_module(
        "M07", Step.RISK, reads=("Opinion@1",), writes=("RiskVerdict@1",), run=judge, mandatory=True
    )


def _run_with_gate(gate, *opinions):
    source = make_module(
        "M99", Step.REASON, writes=("Opinion@1",), run=lambda v: c.Contribution(opinions=opinions)
    )
    modules = [fresh_quality(), normal_market_judge(), source, DecisionEngine]
    if gate is not None:
        modules.append(gate)
    req = replace(request(universe=("ABC",)), multi_horizon=True)
    return execute(req, FakeReader(symbols=("ABC",)), registry(*modules), {})


@pytest.mark.parametrize("gate", [_gate(False), None], ids=["refused", "absent"])
def test_the_policy_score_floor_applies_whatever_the_engine_word(validated, gate):
    validated(entry(5))
    ctx = _run_with_gate(gate, opinion(5, 0.50, threshold=0.40))  # the 5D policy needs 0.60 to watch
    assert ctx.horizon_decisions["ABC", 5].decision.word is c.IdeaWord.WAIT


def test_the_floor_never_raises_a_word(validated):
    validated(entry(5))
    ctx = _run_with_gate(_gate(False), opinion(5, 0.70, threshold=0.80))  # below its own buy level
    assert ctx.horizon_decisions["ABC", 5].decision.word is c.IdeaWord.WAIT


def test_the_experiments_risk_note_is_not_copied_into_horizon_reasons(validated):
    validated(entry(5))
    ctx = _run_with_gate(_gate(True, note="Judged after XYZ."), opinion(5))
    assert "Judged after XYZ." in ctx.decisions["ABC"].reasons
    assert "Judged after XYZ." not in ctx.horizon_decisions["ABC", 5].decision.reasons


def test_an_invalid_horizon_record_does_not_cost_the_experiment_its_decisions(validated, monkeypatch):
    from swing_trade_ml.brain import horizon_judge

    forged = c.HorizonDecision(symbol="ABC", horizon=5, state="nonsense", reason="x")
    monkeypatch.setattr(horizon_judge, "judge_horizons", lambda *a, **k: (forged,))
    ctx = run(opinion(5))
    assert ctx.decisions == run(opinion(5), multi=False).decisions
    assert states(ctx) == {5: "missing", 10: "missing", 15: "missing"}


def test_a_failure_holding_horizon_records_never_breaks_the_run(validated, monkeypatch):
    from swing_trade_ml.brain import constitution

    def boom(*a, **k):
        raise RuntimeError("x")

    validated(entry(5))
    monkeypatch.setattr(constitution, "_enforce_horizons", boom)
    ctx = run(opinion(5))
    assert ctx.decisions == run(opinion(5), multi=False).decisions
    assert ctx.horizon_decisions == {}  # never kept without the constitution's caps
