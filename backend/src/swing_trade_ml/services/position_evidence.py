"""What the brain said when a held stock was bought, and the stock's score today, for the Portfolio screen.

Read-only and display-only. Both answers come from records that already exist; nothing is re-scored here and
nothing is written.

* `entry_decisions_for`: the brain's own stored idea for the stock on the night before the position was opened
  (word, score, model, and why it was or was not a TRADE as saved then). It reads `brain_decisions` as stored,
  so a later re-score or a newer run can never change it. A position the brain did not open, or one with no
  stored decision, is "not recorded": nothing stands in for it.
* `score_now_for`: the newest two scored rows of the score ledger for the stock (one source family, never
  mixed), so the screen shows ONE answer and its change since the previous session. A stock with no scored
  ledger row has no score (None), never a zero.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.strategy_policy import is_staged
from swing_trade_ml.db.models.brain import BrainDecision, BrainRun
from swing_trade_ml.db.models.identity import ScoreLedger
from swing_trade_ml.db.models.trading import Position
from swing_trade_ml.services import identity
from swing_trade_ml.services.brain_score_trail import model_from_reasons
from swing_trade_ml.services.why_not_trade import why_not_trade

# A decision older than this before the entry is not the decision the position was opened on.
MAX_DAYS_BEFORE_ENTRY = 7
LEDGER_LOOKBACK_DAYS = 45
BRAIN_SOURCE = "brain"
# The daily check's writers (score_history / tracker / backfill): one family, shown on its own.
DAILY_SOURCES = ("v1_scan", "tracker", "catch_up", "backfill")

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


def score_now_for(
    db: Session, rows: Iterable[tuple[Position, int | None]], today: date
) -> dict[int, dict[str, Any]]:
    """position id -> {score_now (0-1), score_now_session, score_change (points), score_prev_session}.
    `rows` are (position, security_id). Nothing found -> every field None."""
    rows = list(rows)
    empty = {"score_now": None, "score_now_session": None, "score_change": None, "score_prev_session": None}
    ids = sorted({sid for _, sid in rows if sid is not None})
    ledger_rows: dict[int, list[ScoreLedger]] = {}
    if ids:
        for r in db.scalars(
            select(ScoreLedger)
            .where(
                ScoreLedger.security_id.in_(ids),
                ScoreLedger.status == "scored",
                ScoreLedger.score.is_not(None),
                ScoreLedger.session_date >= today - timedelta(days=LEDGER_LOOKBACK_DAYS),
            )
            .order_by(ScoreLedger.session_date, ScoreLedger.id)
        ):
            ledger_rows.setdefault(r.security_id, []).append(r)
    out: dict[int, dict[str, Any]] = {}
    for position, sid in rows:
        sources = (BRAIN_SOURCE,) if is_staged(position.strategy) else DAILY_SOURCES
        per_day: dict[date, ScoreLedger] = {}
        for r in ledger_rows.get(sid, []) if sid is not None else []:
            if r.source in sources:
                per_day[r.session_date] = r  # ordered by id: the newest write of the session wins
        days = sorted(per_day)
        if not days:
            out[position.id] = dict(empty)
            continue
        now, prev = per_day[days[-1]], (per_day[days[-2]] if len(days) > 1 else None)
        out[position.id] = {
            "score_now": float(now.score),
            "score_now_session": days[-1].isoformat(),
            "score_change": _points(now.score) - _points(prev.score) if prev is not None else None,
            "score_prev_session": days[-2].isoformat() if prev is not None else None,
        }
    return out
