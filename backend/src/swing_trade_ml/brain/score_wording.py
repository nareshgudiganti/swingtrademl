"""#341: plain-English wording for a raw model score and the plan shown next to it (labels only).

The raw model score (e.g. the 5-day swing_classifier) is a ranking, not a calibrated chance, and the
Brain's trade plan is a separate 15-day rule. These helpers only build text; no score, decision or
level is changed here.
"""

from __future__ import annotations

RANK_NOTE = "a ranking, not a chance"


def pts(p: float) -> str:
    """A 0-1 score as a whole number out of 100 ('84'). A non-number stays visible as 'nan'."""
    return f"{p * 100:.0f}"


def below_buy_level(p: float, threshold: float) -> str:
    return f"Model score {pts(p)} is below the buy level {pts(threshold)} ({RANK_NOTE})."


def good_score_refused(p: float, why: str) -> str:
    return f"Good score ({pts(p)}, {RANK_NOTE}), but the risk check said no: {why}"


def plan_score_note(score_horizon: int | None, plan_horizon: int) -> str:
    """Said after a plan whose horizon differs from the score's, or whose score horizon is unknown (M5, #697).

    Empty only when the two horizons match."""
    if score_horizon is None:
        return (
            " The score's horizon is not recorded, so it is a separate reading from this "
            f"{plan_horizon}-day plan: it is not the chance of reaching the plan."
        )
    if score_horizon == plan_horizon:
        return ""
    return (
        f" The score is the {score_horizon}-day model's ranking, a separate reading from this "
        f"{plan_horizon}-day plan: it is not the chance of reaching the plan."
    )
