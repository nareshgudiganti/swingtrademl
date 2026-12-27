# backend/src/swing_trade_ml/brain/replay_scoring.py
"""Strict, pure scoring of one idea against what the stock really did (replay-score).

The locked rule in `m09_learn.outcomes` enters at the decision day's close and
assumes exactly +8% / -4%. This stricter rule is closer to what a real order would
get: it enters at the next day's open, fills a gap at the open (not at the level),
pays slippage and charges (`services/costs.py`) and sells half at +5%. After the
half-out the stop is NOT moved up: that is the cautious reading of a plain stop.

`CostStress` (ps3) asks "does the result survive dearer trading?": charges multiplied and every
fill made a little worse on top of the normal slippage. The default changes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.brain.modules.m09_learn.outcomes import Outcome, score
from swing_trade_ml.services.costs import apply_slippage, compute_charges

# One source of truth: the Brain's decision policy (#239 gap G10). Aliases only; never a copy of the numbers.
HORIZON_BARS = DEFAULT_POLICY.horizon_days
TARGET = DEFAULT_POLICY.target_pct
STOP = DEFAULT_POLICY.stop_pct
HALF_OUT = DEFAULT_POLICY.first_target_pct
POSITION_INR = 40_000.0  # about the smallest position the risk rules allow


@dataclass(frozen=True, slots=True)
class CostStress:
    charges_x: float = 1.0  # brokerage and taxes are multiplied by this
    extra_slip: float = 0.0  # every fill this fraction worse, on top of the normal slippage

    @property
    def label(self) -> str:
        parts = []
        if self.charges_x != 1.0:
            parts.append(f"{self.charges_x:g}x charges")
        if self.extra_slip:
            parts.append(f"fills {self.extra_slip:.2%} worse")
        return ", ".join(parts) or "normal costs"


NORMAL = CostStress()


@dataclass(frozen=True, slots=True)
class StrictOutcome:
    status: str  # target | stop | timeout | open
    net_return: float | None  # fraction of the money put in, after costs; None while open
    days: int | None  # bars held, counting the entry day as 1
    half_out: bool  # half was sold at +5%
    gap: bool  # an exit filled at the open, past the level
    exit_day: date | None


def _sell(price: float, qty: float, stress: CostStress = NORMAL) -> float:
    """Cash received for selling `qty` shares at `price`, after slippage and charges."""
    gross = apply_slippage(price, "SELL") * (1 - stress.extra_slip) * qty
    brokerage, taxes = compute_charges(gross, "SELL")
    return gross - (brokerage + taxes) * stress.charges_x


def _done(status, cash_in, cash_out, days, half_done, gap, day) -> StrictOutcome:
    return StrictOutcome(status, cash_out / cash_in - 1.0, days, half_done, gap, day)


def strict_score(
    bars: pd.DataFrame,
    *,
    horizon: int = HORIZON_BARS,
    target: float = TARGET,
    stop: float = STOP,
    half_out: float | None = HALF_OUT,
    stress: CostStress = NORMAL,
) -> StrictOutcome:
    """`bars`: columns day, open, high, low, close; the first row is the entry day
    (the day after the decision), ascending. The keyword options let the horizon grid
    score other settings with the same costs; the defaults are the settled rule.
    Under `stress` the levels follow the dearer fill, as a live order's would."""
    if bars.empty:
        return StrictOutcome("open", None, None, False, False, None)
    # The bars as plain rows, read in one go: a table row built for every bar was half the time of the
    # owner's evidence pages (PERF-02). A price becomes a number only when its bar is reached, so a hole after
    # the exit is never looked at.
    n = min(len(bars), horizon)
    col = {name: i for i, name in enumerate(bars.columns)}
    rows = (bars if len(bars) == n else bars.iloc[:n]).to_numpy(dtype=object).tolist()
    fill = apply_slippage(float(rows[0][col["open"]]), "BUY") * (1 + stress.extra_slip)
    qty = POSITION_INR / fill
    brokerage, taxes = compute_charges(fill * qty, "BUY")
    cash_in = fill * qty + (brokerage + taxes) * stress.charges_x
    stop_px, target_px = fill * (1 - stop), fill * (1 + target)
    half = None if half_out is None else fill * (1 + half_out)

    held, cash_out, half_done, gap = qty, 0.0, False, False
    at_open, at_high, at_low, at_day = col["open"], col["high"], col["low"], col["day"]
    for i, row in enumerate(rows):
        o, h, lo, day = float(row[at_open]), float(row[at_high]), float(row[at_low]), row[at_day]
        if lo <= stop_px:  # checked first: a bar touching the stop and anything else is the stop
            gap = gap or o <= stop_px
            cash_out += _sell(o if o <= stop_px else stop_px, held, stress)
            return _done("stop", cash_in, cash_out, i + 1, half_done, gap, day)
        if half is not None and not half_done and h >= half:
            cash_out += _sell(o if o >= half else half, qty / 2, stress)
            held, half_done = qty / 2, True
        if h >= target_px:
            gap = gap or o >= target_px
            cash_out += _sell(o if o >= target_px else target_px, held, stress)
            return _done("target", cash_in, cash_out, i + 1, half_done, gap, day)
    if n < horizon:
        return StrictOutcome("open", None, None, half_done, gap, None)
    cash_out += _sell(float(rows[-1][col["close"]]), held, stress)
    return _done("timeout", cash_in, cash_out, horizon, half_done, gap, rows[-1][at_day])


def after_day(df: pd.DataFrame, day: date) -> pd.DataFrame:
    """Bars strictly after the decision day."""
    return df[df["day"] > day].reset_index(drop=True)


def locked_score(df: pd.DataFrame, day: date) -> Outcome | None:
    """The existing M09 rule: entry at the decision day's close. None if there is no such bar."""
    before = df[df["day"] <= day]
    if before.empty:
        return None
    entry = float(before.iloc[-1]["close"])
    return score(entry, after_day(df, day)[["day", "high", "low", "close"]])


def strict_for(df: pd.DataFrame, day: date) -> StrictOutcome:
    return strict_score(after_day(df, day))
