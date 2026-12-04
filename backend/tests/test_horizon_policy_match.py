# ruff: noqa: E501 (long lines in test code)
"""#352: a model whose own target/stop differ from its horizon's policy gets "No decision for this horizon". Pure."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from swing_trade_ml.brain.horizons import (
    DEFAULT_POLICIES,
    NO_DECISION,
    ModelOutput,
    run_all_horizons,
    run_horizon,
)

SESSION = date(2026, 1, 2)
SESSIONS = tuple(d for i in range(40) if (d := SESSION + timedelta(days=i)).weekday() < 5)


def out(horizon: int, target=..., stop=...) -> ModelOutput:
    p = DEFAULT_POLICIES[horizon]
    return ModelOutput(
        f"m{horizon}",
        "v1",
        horizon,
        "final",
        "DEMO",
        SESSION,
        100.0,
        0.95,
        model_target_pct=p.target_pct if target is ... else target,
        model_stop_pct=p.stop_pct if stop is ... else stop,
    )


def run(horizon, o, **kw):
    return run_horizon(horizon, [o], SESSION, SESSIONS, research_caller=True, **kw)


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_matching_numbers_decide(horizon):
    assert run(horizon, out(horizon), require_policy_match=True).decision == "TRADE"


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_tiny_float_noise_still_matches(horizon):
    p = DEFAULT_POLICIES[horizon]
    o = out(horizon, target=p.target_pct + 1e-9, stop=p.stop_pct - 1e-9)
    assert run(horizon, o, require_policy_match=True).decision == "TRADE"


@pytest.mark.parametrize("horizon", [5, 10, 15])
@pytest.mark.parametrize("strict", [False, True])
def test_a_different_target_is_no_decision_with_the_plain_reason(horizon, strict):
    p = DEFAULT_POLICIES[horizon]
    record = run(horizon, out(horizon, target=p.target_pct + 0.01), require_policy_match=strict)
    assert record.decision == NO_DECISION
    assert record.reason.startswith("No decision for this horizon")
    assert f"was trained for +{(p.target_pct + 0.01) * 100:g}% / -{p.stop_pct * 100:g}%" in record.reason
    assert f"this horizon's rule is +{p.target_pct * 100:g}% / -{p.stop_pct * 100:g}%" in record.reason
    assert record.score is None and record.target_pct is None


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_a_different_stop_is_no_decision(horizon):
    p = DEFAULT_POLICIES[horizon]
    record = run(horizon, out(horizon, stop=p.stop_pct + 0.02))
    assert record.decision == NO_DECISION and "was trained for" in record.reason


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_unknown_numbers_are_refused_when_the_strict_check_is_asked(horizon):
    record = run(horizon, out(horizon, target=None, stop=None), require_policy_match=True)
    assert record.decision == NO_DECISION and "not recorded" in record.reason


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_a_missing_stop_alone_is_refused_when_strict(horizon):
    assert run(horizon, out(horizon, stop=None), require_policy_match=True).decision == NO_DECISION


@pytest.mark.parametrize("horizon", [5, 10, 15])
def test_unknown_numbers_keep_todays_behaviour_for_callers_that_do_not_ask(horizon):
    """The existing 5D nightly job passes no numbers and does not ask (its models are endpoint models with no stop)."""
    assert run(horizon, out(horizon, target=None, stop=None)).decision == "TRADE"


def test_run_all_horizons_passes_the_strict_flag_through():
    class Store:
        def __init__(self):
            self.rows = []

        def add(self, record):
            self.rows.append(record)

    outs = [out(h, target=None, stop=None) for h in (5, 10, 15)]
    results = run_all_horizons(
        SESSION, outs, SESSIONS, Store(), symbol="DEMO", research_caller=True, require_policy_match=True
    )
    assert {r.decision for r in results.values()} == {NO_DECISION}
