"""The answer each step gives when no module in it works.

Fallbacks are deliberately simple and cautious. Together they make the empty
brain behave roughly like version 1 does today — the active model's score
against its buy level — while the constitution pass keeps that from turning
into a trade until the risk gate (M07) and the data gateway (M01) exist.

The risk step has no fallback. Its absence is handled by the constitution:
no risk gate means no new trades.
"""

from __future__ import annotations

import math
from collections.abc import Callable

import pandas as pd

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.market_mode import effective_mode
from swing_trade_ml.brain.module import Step
from swing_trade_ml.brain.score_evidence import scoring_model
from swing_trade_ml.brain.score_wording import (
    RANK_NOTE,
    below_buy_level,
    good_score_refused,
    plan_score_note,
    pts,
)
from swing_trade_ml.ml.market_context import classify_regime

# The locked trade rule: +8% target, -4% stop.
TARGET_PCT = 0.08
STOP_PCT = 0.04

_TREND = {"bullish": "up", "bearish": "down"}


def perceive(ctx: BrainContext) -> c.Contribution:
    snapshots = []
    for symbol in ctx.all_symbols:
        if symbol in ctx.snapshots:
            continue  # a module already priced it
        last = ctx.reader.last_close(symbol)
        if last is not None:
            bar_date, close = last
            snapshots.append(c.Snapshot(symbol=symbol, as_of=bar_date, close=float(close)))
    return c.Contribution(snapshots=tuple(snapshots))


def state(ctx: BrainContext) -> c.Contribution:
    """Fills only what the state modules left: the market (when its mode is
    still undecided), the system and the portfolio."""
    market = None
    if ctx.market is None or ctx.market.mode is None:
        market = _market_from_trend(ctx)
    return c.Contribution(
        market=market,
        system=ctx.reader.system_state() if ctx.system is None else None,
        portfolio=(
            c.PortfolioState(book=ctx.request.book, positions=ctx.holdings) if ctx.portfolio is None else None
        ),
    )


JUDGE_MISSING = "The market judge did not answer today, so the brain stays careful."
NO_BREADTH = (
    "The market judge did not answer and market breadth is not available, "
    "so the brain suggests no new trades."
)


def _latest_breadth(ctx: BrainContext) -> float | None:
    """Share of watchlist stocks above their 50-day average on the latest day, or None."""
    try:
        series = ctx.reader.breadth_series()
    except Exception:  # noqa: BLE001 - a missing input is answered by caution, never by a crash
        return None
    if series is None or len(series) == 0:
        return None
    value = series.iloc[-1]
    return float(value) if pd.notna(value) else None


def _market_from_trend(ctx: BrainContext) -> c.MarketState:
    """Used only when no market judge (M10) answered. A missing judge is never a reason to be bold:
    the answer is at best DEFENSIVE, and NO NEW TRADES when breadth is missing too (bad-data drill)."""
    closes = ctx.reader.index_closes()
    regime = classify_regime(closes if closes is not None else pd.Series(dtype=float))
    trend = _TREND.get(regime["regime"], "unknown")
    volatility = regime["volatility_level"]

    if trend == "up":
        trend_reason = "NIFTY's 50-day average is above its 200-day average (up-trend)."
    elif trend == "down":
        trend_reason = "NIFTY's 50-day average is below its 200-day average (down-trend)."
    else:
        trend_reason = "Not enough NIFTY history to judge the trend."
    if volatility == "elevated":
        trend_reason += " Market swings are larger than usual."

    breadth = _latest_breadth(ctx)
    if breadth is None:
        return c.MarketState(
            trend=trend,
            volatility=volatility,
            mode=c.MarketMode.NO_NEW_TRADES,
            reasons=(NO_BREADTH, trend_reason),
        )
    reasons = (
        JUDGE_MISSING,
        trend_reason,
        f"{breadth:.0%} of watchlist stocks are above their 50-day average.",
    )
    return c.MarketState(
        trend=trend, volatility=volatility, breadth_pct=breadth, mode=c.MarketMode.DEFENSIVE, reasons=reasons
    )


def nothing(ctx: BrainContext) -> c.Contribution:
    return c.Contribution()


def _score_identity(ctx: BrainContext) -> dict:
    """Opinion fields naming the model whose scores this run hands out, its horizon (trading days) and the
    question it was trained on. Anything unknown is None."""
    try:
        model = scoring_model(ctx.reader)
    except Exception:  # noqa: BLE001 - a label must never fail a run
        model = None
    horizon = getattr(model, "prediction_horizon_days", None)
    return {
        "horizon_days": horizon if isinstance(horizon, int) and horizon > 0 else None,
        "model_id": getattr(model, "id", None),
        "model_name": getattr(model, "name", None),
        "model_version": getattr(model, "version", None),
        "label_kind": getattr(model, "label_kind", None),
        "target_pct": getattr(model, "target_return_pct", None),
        "stop_pct": getattr(model, "stop_return_pct", None),
    }


def reason(ctx: BrainContext) -> c.Contribution:
    """The active model's score only. Replays skip it unless they carry an as-of model:
    the live model scores the latest bars, which would be look-ahead for a past date."""
    if not ctx.request.live and getattr(ctx.reader, "asof_model", None) is None:
        return c.Contribution()
    opinions = []
    has_model = {o.symbol for o in ctx.opinions if o.source == "model"}
    for symbol in ctx.idea_symbols:
        if symbol in has_model:
            continue  # already scored by a module
        scored = ctx.reader.model_probability(symbol)
        if scored is None:
            continue
        p, threshold, model = scored
        identity = _score_identity(ctx)
        horizon = identity["horizon_days"]
        opinions.append(
            c.Opinion(
                source="model",
                symbol=symbol,
                stance=max(-1.0, min(1.0, 2 * p - 1)),
                confidence=min(1.0, abs(2 * p - 1)),
                probability=p,
                threshold=threshold,
                **identity,  # unknown stays unknown, never a default (M5 and L1, #697)
                reasons=(
                    f"The active model ({model}) scores this stock {pts(p)} out of 100"
                    f"{f' on its {horizon}-day ranking' if horizon is not None else ''}; "
                    f"its buy level is {pts(threshold)}. This is {RANK_NOTE}.",
                ),
            )
        )
    return c.Contribution(opinions=tuple(opinions))


def _model_opinion(ctx: BrainContext, symbol: str) -> c.Opinion | None:
    return next((o for o in ctx.opinions if o.symbol == symbol and o.probability is not None), None)


def decide(ctx: BrainContext) -> c.Contribution:
    """Threshold map: score at or above the buy level (and not refused by the
    risk gate) → TRADE with the locked levels; otherwise WAIT. Holdings → HOLD."""
    decisions = []
    for symbol in ctx.idea_symbols:
        if symbol in ctx.decisions:
            continue  # the decision engine already decided it
        snap = ctx.snapshots.get(symbol)
        if snap is None:
            decisions.append(
                c.Decision(
                    symbol=symbol,
                    kind="idea",
                    word=c.IdeaWord.WAIT,
                    reasons=("No price data for this stock yet.",),
                )
            )
            continue
        opinion = _model_opinion(ctx, symbol)
        if opinion is None:
            why = (
                "Model scores are not replayed for past dates."
                if not ctx.request.live
                else "No model score is available for this stock today."
            )
            decisions.append(c.Decision(symbol=symbol, kind="idea", word=c.IdeaWord.WAIT, reasons=(why,)))
            continue
        p, threshold = opinion.probability, opinion.threshold or 0.5
        if not (math.isfinite(p) and math.isfinite(threshold)):
            decisions.append(
                c.Decision(
                    symbol=symbol,
                    kind="idea",
                    word=c.IdeaWord.WAIT,
                    reasons=("The model score for this stock is not a usable number today.",),
                )
            )
            continue
        if p < threshold:
            decisions.append(
                c.Decision(
                    symbol=symbol,
                    kind="idea",
                    word=c.IdeaWord.WAIT,
                    confidence=p,
                    confidence_source="model",
                    reasons=(below_buy_level(p, threshold),),
                )
            )
            continue
        verdict = ctx.verdicts.get(symbol)
        if verdict is not None and not verdict.allowed:
            decisions.append(
                c.Decision(
                    symbol=symbol,
                    kind="idea",
                    word=c.IdeaWord.WATCH,
                    confidence=p,
                    confidence_source="model",
                    reasons=(good_score_refused(p, verdict.reason),),
                )
            )
            continue
        close = snap.close
        note = plan_score_note(opinion.horizon_days, ctx.request.horizon_days)
        plan_days = (
            f"sold within {ctx.request.horizon_days} trading days at the latest."
            if note
            else f"up to {ctx.request.horizon_days} trading days."
        )
        decisions.append(
            c.Decision(
                symbol=symbol,
                kind="idea",
                word=c.IdeaWord.TRADE,
                confidence=p,
                confidence_source="model",
                entry_low=close,
                entry_high=close,
                target=round(close * (1 + TARGET_PCT), 2),
                stop=round(close * (1 - STOP_PCT), 2),
                qty=verdict.max_qty if verdict is not None else 0,
                horizon_days=ctx.request.horizon_days,
                reasons=(
                    *opinion.reasons,
                    f"Plan: target +8%, stop -4% (plan levels, not a forecast), {plan_days}{note}",
                ),
            )
        )

    for holding in ctx.holdings:
        if holding.symbol in ctx.decisions:
            continue
        decisions.append(
            c.Decision(
                symbol=holding.symbol,
                kind="holding",
                word=c.HoldingWord.HOLD,
                reasons=(
                    "Holding reviews are not installed yet; "
                    "the existing exit rules still manage this position.",
                ),
            )
        )

    market = ctx.market
    mode, suggested = effective_mode(market, ctx.situations)
    reasons = market.reasons if market is not None else ("Market state is unknown.",)
    if suggested:
        reasons = (suggested, *reasons)
    banner = c.Banner(mode=mode, headline=reasons[0] if reasons else mode.value, reasons=reasons)
    return c.Contribution(decisions=tuple(decisions), banner=banner if ctx.banner is None else None)


FALLBACKS: dict[Step, Callable[[BrainContext], c.Contribution]] = {
    Step.PERCEIVE: perceive,
    Step.STATE: state,
    Step.RECOGNISE: nothing,
    Step.REMEMBER: nothing,
    Step.REASON: reason,
    Step.RISK: nothing,  # no fallback: the constitution turns its absence into NO NEW TRADES
    Step.DECIDE: decide,
    Step.LEARN: nothing,
}
