# ruff: noqa: E501 (long explanatory lines)
"""Similar-case evidence for the 5-day idea cards (feature 3). Read only; it scores, ranks and decides nothing.

Everything shown already exists in the research store and is only READ here:

* historical evidence: the 5-day per-horizon record of each idea (`brain_horizon_decisions.memory`, the Brain's
  case memory as it stood at that run): how many past situations matched, how loosely, and the stock's own
  graded past days (`brain_horizon_experience`, up to the run's date) with the first and last day they cover;
* forward evidence, kept apart: this stock's finished live 5-day records (`brain_horizon_outcomes`), counted
  by how they ended, with the span of days they cover. These are the system's own results since it recorded
  them.

Rules the text follows: below the case threshold (the existing `min_similar_cases`, 30) the answer is
"Insufficient evidence"; having the threshold is never called validation; a count is never a chance of
success (no rate, no percentage is returned); the model named is the one that scored that idea, said as
such; 10-day and 15-day records never appear. When the run has no 5-day record (the per-horizon store is
switched off) the answer says it was not recorded; nothing is guessed or taken from another horizon.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import (
    BrainHorizonDecision,
    BrainHorizonExperience,
    BrainHorizonOutcome,
    BrainRun,
)

HORIZON = 5
MIN_CASES = DEFAULT_POLICY.min_similar_cases
INSUFFICIENT = "Insufficient evidence"
NOT_RECORDED = "Similar past cases were not recorded for this idea."
ENOUGH_NOTE = (
    "A count of past situations that looked like this one. It is history, not proof that the model works "
    "and not a chance of success."
)


def _span(first, last) -> dict[str, str | None]:
    return {
        "from": None if first is None else first.isoformat(),
        "to": None if last is None else last.isoformat(),
    }


def _stock_history(db: Session, symbols: list[str], as_of) -> dict[str, dict[str, Any]]:
    rows = db.execute(
        select(
            BrainHorizonExperience.symbol,
            func.count(),
            func.min(BrainHorizonExperience.day),
            func.max(BrainHorizonExperience.outcome_day),
        )
        .where(
            BrainHorizonExperience.symbol.in_(symbols),
            BrainHorizonExperience.horizon_days == HORIZON,
            BrainHorizonExperience.outcome_day <= as_of,
        )
        .group_by(BrainHorizonExperience.symbol)
    ).all()
    return {s: {"graded_days": n, "range": _span(first, last)} for s, n, first, last in rows}


def _forward(db: Session, symbols: list[str], as_of) -> dict[str, dict[str, Any]]:
    rows = db.execute(
        select(
            BrainHorizonDecision.symbol,
            BrainHorizonOutcome.exit_reason,
            BrainHorizonOutcome.input_session,
            BrainHorizonOutcome.exit_session,
        )
        .join(BrainHorizonOutcome, BrainHorizonOutcome.horizon_decision_id == BrainHorizonDecision.id)
        .where(
            BrainHorizonDecision.symbol.in_(symbols),
            BrainHorizonDecision.horizon_days == HORIZON,
            BrainHorizonOutcome.status == "complete",
            BrainHorizonOutcome.exit_session <= as_of,
        )
    ).all()
    by: dict[str, dict[str, Any]] = {}
    for symbol, reason, first, last in rows:
        entry = by.setdefault(symbol, {"finished": 0, "ended": Counter(), "first": first, "last": last})
        entry["finished"] += 1
        entry["ended"][reason or "unknown"] += 1
        entry["first"], entry["last"] = min(entry["first"], first), max(entry["last"], last)
    return {
        s: {"finished": e["finished"], "ended": dict(e["ended"]), "range": _span(e["first"], e["last"])}
        for s, e in by.items()
    }


def for_run(db: Session, run_id: str) -> dict[str, Any] | None:
    """The 5-day similar-case evidence of every idea of one run, or None for an unknown run."""
    run = db.get(BrainRun, run_id)
    if run is None:
        return None
    as_of = run.as_of.astimezone(IST).date()
    decisions = list(
        db.execute(
            select(BrainHorizonDecision).where(
                BrainHorizonDecision.run_id == run_id, BrainHorizonDecision.horizon_days == HORIZON
            )
        ).scalars()
    )
    symbols = sorted({d.symbol for d in decisions})
    history = _stock_history(db, symbols, as_of) if symbols else {}
    forward = _forward(db, symbols, as_of) if symbols else {}
    items: dict[str, dict[str, Any]] = {}
    for d in decisions:
        memory = d.memory or {}
        n = memory.get("n_similar")
        enough = isinstance(n, int) and n >= MIN_CASES
        items[d.symbol] = {
            "horizon_days": HORIZON,
            "recorded": isinstance(n, int),
            "status": "enough_cases" if enough else "insufficient" if isinstance(n, int) else "not_recorded",
            "headline": ENOUGH_NOTE if enough else INSUFFICIENT if isinstance(n, int) else NOT_RECORDED,
            "min_cases": MIN_CASES,
            "model": {
                "name": d.model_name,
                "version": d.model_version,
                "note": "The model that scored this idea; the cases are market history, not its results",
            },
            "historical": {
                "similar_cases": n if isinstance(n, int) else None,
                "situation": memory.get("key") or None,
                "widened": memory.get("widened") or [],
                "stock_graded_days": history.get(d.symbol, {}).get("graded_days", 0),
                "stock_evidence_range": history.get(d.symbol, {}).get("range", _span(None, None)),
            },
            "forward": {
                "finished_records": forward.get(d.symbol, {}).get("finished", 0),
                "ended": forward.get(d.symbol, {}).get("ended", {}),
                "range": forward.get(d.symbol, {}).get("range", _span(None, None)),
            },
        }
    return {"run_id": run_id, "horizon_days": HORIZON, "min_cases": MIN_CASES, "items": items}
