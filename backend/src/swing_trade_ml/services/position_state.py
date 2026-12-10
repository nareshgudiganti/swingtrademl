"""Where an open position stands against ITS OWN stop and target (C4). Display only.

The positions screen used to decide "Stop reached" / "Near target" from the plan percentages (-4%, +5%,
+8%) and ignored the stop and target stored on the position. A position with an ATR stop at -2.6% showed
"Hold" at -3% (its real stop had already crossed); one with a stop at -6% showed "Stop reached" at -4%.
The sweep that sells (`services/execution.py::exit_reason_for`) sells at `price <= stop_loss` and
`price >= take_profit`, so the screen now reads the same stored levels, worked out here once, on the server.

Read only: nothing here sells, moves a stop or touches a stored position. A stop that a trailing rule or a
half sale raised above the entry still counts; it is the stored stop, so it is what the sweep acts on.

When a position has no stored stop (or target) the plan percentage is used and the answer says so
(`stop_basis` / `target_basis` = "plan"), so a screen can label it "plan levels (no stop set)".
"""

from __future__ import annotations

from typing import Any

from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY

#: "Near" a line means within this many percentage points of it (the same width the screen always used).
NEAR_PTS = 1.0

STATES = (
    "stop",
    "near_stop",
    "target",
    "near_target",
    "half",
    "near_half",
    "watch",
    "hold",
    "no_price",
)


def _pct(fraction: float) -> float:
    return round(fraction * 100, 2)


def compute(
    *,
    entry_price: float | None,
    price: float | None,
    stop_loss: float | None,
    take_profit: float | None,
    watch: bool = False,
) -> dict[str, Any]:
    """The state of one open position and the levels it was judged against.

    Percentages are relative to the entry price. The half-profit mark is the plan's (the stored levels have no
    half); it is left out (None) when the stored target is not above it."""
    plan_stop, plan_half, plan_target = (
        -_pct(DEFAULT_POLICY.stop_pct),
        _pct(DEFAULT_POLICY.first_target_pct),
        _pct(DEFAULT_POLICY.target_pct),
    )
    entry = float(entry_price) if entry_price else 0.0
    stop_stored = bool(stop_loss and stop_loss > 0 and entry > 0)
    target_stored = bool(take_profit and take_profit > 0 and entry > 0)
    stop_pct = round((stop_loss / entry - 1) * 100, 2) if stop_stored else plan_stop
    target_pct = round((take_profit / entry - 1) * 100, 2) if target_stored else plan_target
    half_pct = plan_half if plan_half < target_pct else None
    levels = {
        "stop_basis": "stored" if stop_stored else "plan",
        "target_basis": "stored" if target_stored else "plan",
        "stop_pct": stop_pct,
        "half_pct": half_pct,
        "target_pct": target_pct,
        "near_pts": NEAR_PTS,
    }
    if entry > 0:
        levels["stop_price"] = round(entry * (1 + stop_pct / 100), 2)
        levels["target_price"] = round(entry * (1 + target_pct / 100), 2)
        levels["half_price"] = round(entry * (1 + half_pct / 100), 2) if half_pct is not None else None
    if not price or price <= 0 or entry <= 0:
        return {"state": "no_price", **levels}

    ret = (price / entry - 1) * 100
    # The sweep's own comparison on the stored levels (price <= stop, price >= target), so the screen never
    # says "reached" for a position the sweep would leave alone, or the other way round.
    if (stop_stored and price <= stop_loss) or (not stop_stored and ret <= stop_pct):
        state = "stop"
    elif (target_stored and price >= take_profit) or (not target_stored and ret >= target_pct):
        state = "target"
    elif ret >= target_pct - NEAR_PTS:
        state = "near_target"
    elif half_pct is not None and ret >= half_pct:
        state = "half"
    elif ret <= stop_pct + NEAR_PTS:
        state = "near_stop"
    elif half_pct is not None and ret >= half_pct - NEAR_PTS:
        state = "near_half"
    elif watch:
        state = "watch"
    else:
        state = "hold"
    return {"state": state, **levels}


__all__ = ["NEAR_PTS", "STATES", "compute"]
