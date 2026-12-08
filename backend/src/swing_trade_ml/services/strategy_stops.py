"""The stop-loss percent each strategy type really uses, for display (#476). Changes no stop and no trade.

The Strategies screen labelled a strategy Conservative or Aggressive from the stored `Strategy.stop_loss_pct`,
but the production strategy (ml_swing) ignores that column and takes the settled -4% from settings. Each rule
below mirrors its strategy's own code; tests pin the source lines so the two cannot drift apart silently.
"""

from __future__ import annotations

from typing import Any

from swing_trade_ml.core.config import settings


def effective_stop_pct(
    strategy_type: str, stop_loss_pct: float | None, params: dict[str, Any] | None
) -> float | None:
    """The stop percent the strategy applies at entry, or None when it is set per decision (the Brain)."""
    if strategy_type == "ml_swing":  # strategies/ml_swing.py: price * (1 - settings.ML_STOP_RETURN_PCT)
        return settings.ML_STOP_RETURN_PCT
    if strategy_type == "sma_crossover":  # self.config.stop_loss_pct or settings.DEFAULT_STOP_LOSS_PCT
        return stop_loss_pct or settings.DEFAULT_STOP_LOSS_PCT
    if strategy_type == "long_term_value":  # self.params["stop_loss_pct"], params over the class defaults
        from swing_trade_ml.strategies.long_term_value import LongTermValueStrategy

        merged = {**LongTermValueStrategy.default_params, **(params or {})}
        return float(merged["stop_loss_pct"])
    return None  # the Brain sets each stop from its own decision; unknown types make no claim
