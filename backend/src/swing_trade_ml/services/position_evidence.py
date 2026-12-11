"""What the brain said when a held stock was bought, and the stock's score today, for the Portfolio screen.

Read-only and display-only. Both answers come from records that already exist; nothing is re-scored here and
nothing is written.

* `entry_decisions_for`: the brain's own stored idea for the stock on the night before the position was opened
  (word, score, model, and why it was or was not a TRADE as saved then). It reads `brain_decisions` as stored,
  so a later re-score or a newer run can never change it. A position the brain did not open, or one with no
  stored decision, is "not recorded": nothing stands in for it.
* `score_now_for`: the last two points of the stock's own score line (`brain_trail` / `stock_trail`, which
  read the score ledger with the one-model rule), so the screen shows ONE answer, the same line as the stock
  page. A change across a model switch is never shown. No score is None, never a zero.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.strategy_policy import is_staged
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.trading import Position
from swing_trade_ml.services import identity
from swing_trade_ml.services.brain_score_trail import brain_trail, model_from_reasons
from swing_trade_ml.services.score_history import stock_trail
from swing_trade_ml.services.why_not_trade import why_not_trade

# A decision older than this before the entry is not the decision the position was opened on.
MAX_DAYS_BEFORE_ENTRY = 7

NOT_RECORDED: dict[str, Any] = {
    "recorded": False,
    "word": None,
    "score": None,
    "model_version": None,
    "why_not": [],
    "session": None,
}


def stored_score(d: BrainDecision) -> float | None:
    """0-1, only when the stored confidence is a real score (the same rule as the Reports page)."""
    return float(d.confidence) if d.score_source and d.confidence is not None else None


def _entry_decision(db: Session, position: Position, symbol: str, security_id: int | None) -> dict[str, Any]:
    entry_at = position.entry_at
    run = db.execute(
        select(BrainRun)
        .where(
            BrainRun.kind == "nightly",
            BrainRun.live.is_(True),
            BrainRun.status == "done",
            BrainRun.book == position.mode,
            BrainRun.as_of <= entry_at,
            BrainRun.as_of >= entry_at - timedelta(days=MAX_DAYS_BEFORE_ENTRY),
        )
        .order_by(BrainRun.as_of.desc(), BrainRun.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if run is None:
        return dict(NOT_RECORDED)
    day = run.as_of.astimezone(IST).date()
    # The symbol the stock had that night (a later rename must not hide the stored decision).
    names = {symbol}
    if security_id is not None:
        ref = identity.get_ref(db, security_id, on_date=day)
        if ref is not None and ref.symbol:
            names = {ref.symbol}
    d = db.execute(
        select(BrainDecision)
        .where(BrainDecision.run_id == run.id, BrainDecision.kind == "idea", BrainDecision.symbol.in_(names))
        .limit(1)
    ).scalar_one_or_none()
    if d is None:
        return dict(NOT_RECORDED)
    reasons = list(d.reasons or [])
    return {
        "recorded": True,
        "word": d.word,
        "score": stored_score(d),
        "model_version": d.model_version or model_from_reasons(reasons),
        "why_not": why_not_trade(
            {
                "word": d.word,
                "reasons": reasons,
                "downgraded_from": d.downgraded_from,
                "downgrade_reason": d.downgrade_reason,
                "overruled_word": d.overruled_word,
                "overrule_reason": d.overrule_reason,
            },
            reason_private=False,
        ),
        "session": day.isoformat(),
    }


def entry_decisions_for(
    db: Session, rows: Iterable[tuple[Position, str]], security_by_instrument: dict[int, int | None]
) -> dict[int, dict[str, Any]]:
    """position id -> the decision stored at entry. `rows` are (position, symbol)."""
    out: dict[int, dict[str, Any]] = {}
    for position, symbol in rows:
        if not is_staged(position.strategy):
            out[position.id] = dict(NOT_RECORDED)  # not a brain position: the brain made no entry decision
            continue
        out[position.id] = _entry_decision(
            db, position, symbol, security_by_instrument.get(position.instrument_id)
        )
    return out


def _points(score: float) -> int:
    return round(score * 100)


TRAIL_LIMIT = 10


def _trail_for(db: Session, position: Position, symbol: str) -> list[dict[str, Any]]:
    """The stock's own score line, the SAME selection the stock page uses: the brain's line for a brain
    position (`brain_trail`), else the daily-check line (`stock_trail`, one model)."""
    if is_staged(position.strategy):
        return brain_trail(db, symbol, limit=TRAIL_LIMIT)
    return stock_trail(db, position.instrument_id, limit=TRAIL_LIMIT)


def score_now_for(db: Session, rows: Iterable[tuple[Position, str]]) -> dict[int, dict[str, Any]]:
    """position id -> today's score and its change, read from the same trail the stock page draws.

    Fields: score_now (0-1), score_now_session, score_now_model, score_change (points) with
    score_prev_session, and score_change_state: "ok" | "no_previous" (only one reading) | "new_model" (the
    model changed between the two readings, so no change is shown: a number between two models is not a
    move) | "no_score". Nothing found -> every value None, never a zero."""
    out: dict[int, dict[str, Any]] = {}
    for position, symbol in rows:
        trail = [p for p in _trail_for(db, position, symbol) if p.get("score") is not None]
        if not trail:
            out[position.id] = {
                "score_now": None,
                "score_now_session": None,
                "score_now_model": None,
                "score_change": None,
                "score_prev_session": None,
                "score_change_state": "no_score",
            }
            continue
        now = trail[-1]
        prev = trail[-2] if len(trail) > 1 else None
        if prev is None:
            state, change = "no_previous", None
        elif prev.get("model_version") != now.get("model_version"):
            state, change = "new_model", None
        else:
            state, change = "ok", _points(now["score"]) - _points(prev["score"])
        out[position.id] = {
            "score_now": float(now["score"]),
            "score_now_session": now["date"],
            "score_now_model": now.get("model_version"),
            "score_change": change,
            "score_prev_session": prev["date"] if prev is not None and change is not None else None,
            "score_change_state": state,
        }
    return out
