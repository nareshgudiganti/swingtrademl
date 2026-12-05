"""The constitution pass: the last thing every run does, and it cannot be
switched off. It only ever lowers decisions (via `contracts.downgrade`).

C1  no TRADE without an allowed verdict from the mandatory risk gate
C2  no risk gate, an owner halt, market-wide data not fresh, the market judge
    (M10) not answering, or a module already writing a NO NEW TRADES banner
    → banner NO NEW TRADES, every TRADE → WATCH
C3  a defensive suggestion from situation recognition (M04) turns a NORMAL
    banner DEFENSIVE
C5  data not checked, or stale → TRADE capped at WATCH
C11 every stock in the run gets a decision with a reason
C12 a TRADE must carry a usable plan: finite prices with 0 < stop < entry < target, and a share count
    no larger than the risk gate approved; otherwise it becomes WAIT (bad-data drill)
C13 a required check that did not answer → TRADE capped at WATCH, the reason names it (#261 AC-23):
    the decision rules (M08) did not answer, or the score's model version is unknown. A missing
    market judge is part of C2. Design: docs/superpowers/specs/2026-12-04-a4-required-check-entry-
    block-design.md (owner decisions 4 Dec 2026).
"""

from __future__ import annotations

import math
from dataclasses import replace

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.market_mode import effective_mode
from swing_trade_ml.core import research_config
from swing_trade_ml.core.logging import get_logger

log = get_logger(__name__)

NO_RISK_GATE = "The risk gate is not installed or did not run, so the brain will not suggest new trades."
NOT_APPROVED = "The risk gate did not approve this trade."
DATA_NOT_CHECKED = "Data quality was not checked (the data gateway is not installed)."
BAD_PLAN = "The trade plan's prices are not usable (stop, buy range and target must be real prices in order)."
MARKET_JUDGE_MISSING = "The market judge did not answer today, so the brain suggests no new trades."
DECISION_RULES_MISSING = "The decision rules did not run today, so this idea is held at WATCH."
MODEL_UNKNOWN = "The score cannot be tied to a known model version today, so this idea is held at WATCH."


def _answered(ctx: BrainContext, module_id: str) -> bool:
    """`module_id` answered in this run, by the run trace (the signal the evidence record reads). A module
    that failed, was too slow, ran in shadow, was switched off, was rejected or is not installed did not."""
    return any(e.module_id == module_id and e.status == "used" for e in ctx.trace)


def market_judge_answered(ctx: BrainContext) -> bool:
    """The market judge (M10) answered. M03 writes the market's facts but leaves the mode to M10."""
    return _answered(ctx, "M10")


def decision_rules_answered(ctx: BrainContext) -> bool:
    """The decision rules (M08, the only decide module) answered; otherwise the decide fallback turned scores
    straight into words without any idea rule."""
    return _answered(ctx, "M08")


def prediction_identity_known(opinion: c.Opinion | None, score_model: dict | None) -> bool:
    """The score behind an idea can be named: a combined opinion carries its own evidence; the active
    model's score needs the run's model record with a version. No opinion → nothing to name (True)."""
    if opinion is None:
        return True
    if opinion.source == "combined":
        return bool(opinion.evidence)
    return bool(score_model and score_model.get("version"))


def _score_model(ctx: BrainContext) -> dict | None:
    # Imported here: score_evidence pulls in model code the constitution does not otherwise need.
    from swing_trade_ml.brain.score_evidence import scoring_model_record

    return scoring_model_record(ctx.reader)


def _required_check_missing(ctx: BrainContext, d: c.Decision, score_model: dict | None) -> str | None:
    """C13: the reason a TRADE must wait for a required check that did not answer, or None."""
    from swing_trade_ml.brain.opinions import pick_opinion

    if not decision_rules_answered(ctx):
        return DECISION_RULES_MISSING
    opinion = pick_opinion(o for o in ctx.opinions if o.symbol == d.symbol)
    if not prediction_identity_known(opinion, score_model):
        return MODEL_UNKNOWN
    return None


def plan_is_usable(stop: object, entry_low: object, entry_high: object, target: object) -> bool:
    """0 < stop < entry_low <= entry_high < target, every one a finite number. Shared with the order
    approval step, so both boundaries apply the same rule."""
    values = [_finite(v) for v in (stop, entry_low, entry_high, target)]
    if any(v is None for v in values):
        return False
    s, lo, hi, t = values
    return 0 < s < lo <= hi < t


def _finite(v: object) -> float | None:
    """A real number (stored Decimals included), or None for missing, NaN, infinity, bools and text."""
    if v is None or isinstance(v, bool | str):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _no_new_trades_reasons(ctx: BrainContext) -> list[str]:
    reasons = []
    system = ctx.system
    if system is not None and system.entries_halted:
        why = f": {system.halt_reason}" if system.halt_reason else ""
        reasons.append(f"Owner paused new buys{why}.")
    overall = ctx.quality.get("*")
    if overall is not None and not overall.fresh:
        detail = overall.issues[0] if overall.issues else f"quality score {overall.score:.2f}"
        reasons.append(f"Market data is not reliable today: {detail}")
    if not ctx.risk_gate_ran:
        reasons.append(NO_RISK_GATE)
    if not market_judge_answered(ctx):
        reasons.append(MARKET_JUDGE_MISSING)
    if ctx.banner is not None and ctx.banner.mode is c.MarketMode.NO_NEW_TRADES:
        # A module already said no new trades (M10 judge). Hold every TRADE to that here too,
        # so safety does not depend on M07 having denied each idea as well.
        headline = ctx.banner.headline or "The market mode says no new trades today."
        reasons.append(headline)
        reasons.extend(r for r in ctx.banner.reasons if r != headline)
    return reasons


def _cap_trade(
    ctx: BrainContext,
    d: c.Decision,
    stop_reasons: list[str],
    score_model: dict | None = None,
    *,
    identity_checked: bool = False,
) -> c.Decision:
    if d.word is not c.IdeaWord.TRADE:
        return d
    if stop_reasons:
        return c.downgrade(d, c.IdeaWord.WATCH, stop_reasons[0])
    verdict = ctx.verdicts.get(d.symbol)
    if verdict is None or not verdict.allowed:
        return c.downgrade(d, c.IdeaWord.WATCH, NOT_APPROVED)
    quality = ctx.quality.get(d.symbol)
    if quality is None:
        return c.downgrade(d, c.IdeaWord.WATCH, DATA_NOT_CHECKED)
    if not quality.fresh:
        detail = "; ".join(quality.issues) or f"quality score {quality.score:.2f}"
        return c.downgrade(d, c.IdeaWord.WATCH, f"Data is not reliable today ({detail}).")
    missing = None if identity_checked else _required_check_missing(ctx, d, score_model)
    if missing:
        return c.downgrade(d, c.IdeaWord.WATCH, missing)
    return _check_plan(d, verdict)


def _check_plan(d: c.Decision, verdict: c.RiskVerdict) -> c.Decision:
    """C12: a TRADE needs real, ordered prices and a size inside what the risk gate approved."""
    if (
        not plan_is_usable(d.stop, d.entry_low, d.entry_high, d.target)
        or not isinstance(d.qty, int)
        or d.qty < 0
    ):
        return c.downgrade(d, c.IdeaWord.WAIT, BAD_PLAN)
    if d.qty > verdict.max_qty:
        return replace(
            d,
            qty=verdict.max_qty,
            reasons=(*d.reasons, f"Size lowered to the {verdict.max_qty} shares the risk gate approved."),
        )
    return d


def _enforce_horizons(ctx: BrainContext, stop_reasons: list[str]) -> None:
    """#697 L1: C1, C2, C5 and C12 hold per-horizon records too, and every idea stock gets an explicit
    answer for every horizon. A decided record already proved its model's identity (horizon_judge.py)."""
    for symbol in ctx.idea_symbols:
        for horizon in research_config.active().horizons:
            record = ctx.horizon_decisions.get((symbol, horizon))
            if record is None:
                ctx.horizon_decisions[symbol, horizon] = c.HorizonDecision(
                    symbol=symbol,
                    horizon=horizon,
                    state="missing",
                    reason="The decision rules did not judge this horizon.",
                )
            elif record.decision is not None:
                capped = _cap_trade(ctx, record.decision, stop_reasons, identity_checked=True)
                ctx.horizon_decisions[symbol, horizon] = replace(record, decision=capped)


def enforce(ctx: BrainContext) -> None:
    stop_reasons = _no_new_trades_reasons(ctx)
    if stop_reasons:
        ctx.banner = c.Banner(
            mode=c.MarketMode.NO_NEW_TRADES,
            headline=stop_reasons[0],
            reasons=tuple(dict.fromkeys(stop_reasons)),
        )
    elif ctx.banner is None:
        ctx.banner = c.Banner(mode=c.MarketMode.DEFENSIVE, headline="Market state is unknown.")
    elif ctx.banner.mode is c.MarketMode.NORMAL:
        # C3: a defensive suggestion from situation recognition is never lost,
        # whichever module wrote the banner.
        mode, suggested = effective_mode(ctx.market, ctx.situations)
        if suggested:
            ctx.banner = c.Banner(mode=mode, headline=suggested, reasons=(suggested, *ctx.banner.reasons))

    for symbol in ctx.idea_symbols:
        if symbol not in ctx.decisions:
            ctx.decisions[symbol] = c.Decision(
                symbol=symbol,
                kind="idea",
                word=c.IdeaWord.WAIT,
                reasons=("No decision was produced for this stock.",),
            )
    for symbol in ctx.held_symbols:
        if symbol not in ctx.decisions:
            ctx.decisions[symbol] = c.Decision(
                symbol=symbol,
                kind="holding",
                word=c.HoldingWord.MONITOR,
                reasons=("No review was produced for this holding.",),
            )

    score_model = (
        _score_model(ctx) if any(d.word is c.IdeaWord.TRADE for d in ctx.decisions.values()) else None
    )
    for symbol, decision in list(ctx.decisions.items()):
        ctx.decisions[symbol] = _cap_trade(ctx, decision, stop_reasons, score_model)

    if ctx.request.multi_horizon:
        try:
            _enforce_horizons(ctx, stop_reasons)
        except Exception as exc:  # noqa: BLE001 - research records never fail a run
            ctx.horizon_decisions.clear()  # none is kept without these caps
            log.warning("brain.horizons.not_enforced", run_id=ctx.request.run_id, error=str(exc))
