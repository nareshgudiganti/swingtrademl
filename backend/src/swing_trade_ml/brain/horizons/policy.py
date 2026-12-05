"""The approved decision policy for each horizon, in one table.

Each horizon keeps its own pinned trade rule. The numbers are copies of the rules that are already
pinned elsewhere (copied, not imported: the h05 lane allows no outside importers), and a test checks
they still match:

- 5D: the h05 lane's fixed-rule shadow trade (brain/lanes/h05_protocol.py): +2% / -4% within 5 sessions.
- 10D: the 10d lane slot (services/lane_slots.py): +6% / -3.5% within 10 sessions.
- 15D: the 15d lane slot and the brain's locked rule: +8% / -4%, half out at +5%, within 15 sessions.

The score thresholds turn a model score (0..1) into the Brain's idea words: TRADE >= 0.80, WATCH >= 0.60,
else WAIT, the same for every horizon (owner decision 2026-11-20, #387). Changing one is an edit here,
never in the workflow.
"""

from __future__ import annotations

from dataclasses import dataclass

HORIZONS = (5, 10, 15)


@dataclass(frozen=True, slots=True)
class HorizonPolicy:
    horizon: int  # exchange sessions
    code: str  # names the policy on every stored record
    target_pct: float
    stop_pct: float
    half_out_pct: float | None
    max_sessions: int
    trade_min_score: float = 0.80  # the owner reads ideas scored above 80 only
    watch_min_score: float = 0.60
    approved: bool = True  # False = the workflow records "No decision for this horizon"
    # Registry roles whose models may decide. Only a model frozen after a passed history test (`final`) may,
    # for every horizon. Letting 5D also take a production-marked model is owner decision D1, still PENDING
    # (the plan recommends it); until the owner approves it, no horizon accepts `prod`.
    eligible_roles: frozenset[str] = frozenset({"final"})


DEFAULT_POLICIES: dict[int, HorizonPolicy] = {
    5: HorizonPolicy(
        5,
        "h5-policy-v1",
        target_pct=0.02,
        stop_pct=0.04,
        half_out_pct=None,
        max_sessions=5,
    ),
    10: HorizonPolicy(
        10, "h10-policy-v1", target_pct=0.06, stop_pct=0.035, half_out_pct=None, max_sessions=10
    ),
    15: HorizonPolicy(
        15, "h15-policy-v1", target_pct=0.08, stop_pct=0.04, half_out_pct=0.05, max_sessions=15
    ),
}


# Two rules are the same when they differ by less than this (a fraction: 1e-6 = 0.0001 percentage points).
RULE_TOLERANCE = 1e-6


def same_rule(a: float | None, b: float | None) -> bool:
    """True when both are missing or both are given and agree within the tolerance."""
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= RULE_TOLERANCE


def pct_text(value: float | None, sign: str) -> str:
    return "not recorded" if value is None else f"{sign}{value * 100:g}%"


def policy_refusal(
    label: str,
    model_target_pct: float | None,
    model_stop_pct: float | None,
    policy: HorizonPolicy,
    require_policy_match: bool,
) -> str | None:
    """Why the model's own target/stop differ from this horizon's rule, or None when they agree.

    A number that is given and differs is always a refusal. A number that is not given (None) is a refusal
    only when the caller asked for the strict check (`require_policy_match`), the safe direction for new
    callers. Shared by the horizon workflow and by the recommendation classifier (#697)."""
    pairs = ((model_target_pct, policy.target_pct), (model_stop_pct, policy.stop_pct))
    differs = any(m is not None and abs(m - p) > RULE_TOLERANCE for m, p in pairs)
    missing = require_policy_match and any(m is None for m, _ in pairs)
    if not (differs or missing):
        return None
    return (
        f"{label} was trained for {pct_text(model_target_pct, '+')} / {pct_text(model_stop_pct, '-')}, "
        f"this horizon's rule is {pct_text(policy.target_pct, '+')} / {pct_text(policy.stop_pct, '-')}"
    )


def policy_for_rule(
    horizon: int | None,
    target_pct: float | None,
    stop_pct: float | None,
    half_out_pct: float | None,
    policies: dict[int, HorizonPolicy] | None = None,
) -> HorizonPolicy | None:
    """The approved policy whose horizon, target, stop and half-out all equal these numbers, else None.
    The Brain's plan (+8% / -4% / half out at +5% / 15 sessions) is `h15-policy-v1`."""
    if horizon is None:
        return None
    policy = (policies or DEFAULT_POLICIES).get(horizon)
    if policy is None or not policy.approved or policy.horizon != horizon:
        return None
    ok = (
        same_rule(target_pct, policy.target_pct)
        and same_rule(stop_pct, policy.stop_pct)
        and same_rule(half_out_pct, policy.half_out_pct)
    )
    return policy if ok else None
