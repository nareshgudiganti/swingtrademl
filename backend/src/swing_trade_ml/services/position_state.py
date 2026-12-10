"""Where an open position stands against ITS OWN stop and target (C4). Display only.

The positions screen used to decide "Stop reached" / "Near target" from the plan percentages (-4%, +5%,
+8%) and ignored the stop and target stored on the position. A position with an ATR stop at -2.6% showed
"Hold" at -3% (its real stop had already crossed); one with a stop at -6% showed "Stop reached" at -4%.
The sweep that sells (`services/execution.py::exit_reason_for`) sells at `price <= stop_loss` and
`price >= take_profit`, so the screen now reads the same stored levels, worked out here once, on the server.

Read only: nothing here sells, moves a stop or touches a stored position. A stop that a trailing rule or a
half sale raised above the entry still counts; it is the stored stop, so it is what the sweep acts on.

NEVER the current global rules. A level the position did not store is "missing" (None), not replaced by a plan
percentage: no stored stop = state "no_stop" (the screen says "unavailable"); no stored target = no target
judgement; no stored half-sale mark (`scale_out_at_pct`, from the position's entry snapshot) = no half mark.
"""

from __future__ import annotations

from typing import Any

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
    "no_stop",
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
    scale_out_at_pct: float | None = None,
    watch: bool = False,
) -> dict[str, Any]:
    """The state of one open position and the levels it was judged against.

    Percentages are relative to the entry price. `scale_out_at_pct` is the half-sale mark stored on the
    position at entry, as a fraction (0.05 = +5%); without it, or when the stored target is not above it,
    there is no half mark (None)."""
    entry = float(entry_price) if entry_price else 0.0
    stop_stored = bool(stop_loss and stop_loss > 0 and entry > 0)
    target_stored = bool(take_profit and take_profit > 0 and entry > 0)
    stop_pct = round((stop_loss / entry - 1) * 100, 2) if stop_stored else None
    target_pct = round((take_profit / entry - 1) * 100, 2) if target_stored else None
    half_pct = _pct(scale_out_at_pct) if scale_out_at_pct and scale_out_at_pct > 0 else None
    if half_pct is not None and target_pct is not None and half_pct >= target_pct:
        half_pct = None
    levels: dict[str, Any] = {
        "stop_basis": "stored" if stop_stored else "missing",
        "target_basis": "stored" if target_stored else "missing",
        "stop_pct": stop_pct,
        "half_pct": half_pct,
        "target_pct": target_pct,
        "near_pts": NEAR_PTS,
    }
    if entry > 0:
        levels["stop_price"] = round(entry * (1 + stop_pct / 100), 2) if stop_pct is not None else None
        levels["target_price"] = round(entry * (1 + target_pct / 100), 2) if target_pct is not None else None
        levels["half_price"] = round(entry * (1 + half_pct / 100), 2) if half_pct is not None else None
    if not price or price <= 0 or entry <= 0:
        return {"state": "no_price", **levels}
    if not stop_stored:
        return {"state": "no_stop", **levels}

    ret = (price / entry - 1) * 100
    # The sweep's own comparison on the stored levels (price <= stop, price >= target), so the screen never
    # says "reached" for a position the sweep would leave alone, or the other way round.
    if price <= stop_loss:
        state = "stop"
    elif target_stored and price >= take_profit:
        state = "target"
    elif target_pct is not None and ret >= target_pct - NEAR_PTS:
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
