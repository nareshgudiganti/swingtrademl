"""INT-06: does one stock's score on one session agree across the ledger, the score line and the headline?

For a stock (`security_id`), one session and one horizon, the same score is read in three places:

* the ledger row: the newest revision in `score_ledger` for that session and horizon;
* the trail point: the day's point on the score line (`brain_score_trail.brain_trail`, the Brain's own line);
* the headline: what the owner's stock-intelligence read shows as the latest value (the Brain's per-horizon
  assessment, and the research record's latest score).

This module only LISTS disagreements. It never repairs a row and never writes; nothing in the brain, the risk
gate or an order path reads it. A mismatch is a finding for a person (or a nightly alert), not something to
auto-fix: the ledger is append-only on purpose.

The headline moves on every session, so it is compared only when its own session is the one asked about;
otherwise the check is listed as skipped, never as a pass or a failure.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.brain import BrainDecision
from swing_trade_ml.services import stock_intelligence
from swing_trade_ml.services.brain_score_trail import brain_trail
from swing_trade_ml.services.identity import ledger

TOLERANCE = 1e-9
TRAIL_DAYS = 90

# Mismatch kinds, so a caller can count or alert on them.
VALUE_DIFFERS = "value_differs"
MISSING_TRAIL_POINT = "missing_trail_point"
MISSING_HEADLINE_LEDGER_ROW = "missing_ledger_row_for_headline"


@dataclass(frozen=True, slots=True)
class Mismatch:
    kind: str
    between: str  # which two places disagree, e.g. "ledger_vs_trail"
    horizon_days: int | None
    ledger_score: float | None
    other_score: float | None
    detail: str


@dataclass(frozen=True, slots=True)
class ScoreConsistency:
    security_id: int
    session_date: date
    horizon_days: int | None
    checked: tuple[str, ...]  # comparisons that were made
    skipped: tuple[str, ...]  # comparisons that could not be made, each with its reason
    mismatches: tuple[Mismatch, ...]

    @property
    def consistent(self) -> bool:
        return not self.mismatches


def _differs(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return (a is None) != (b is None)
    return abs(a - b) > TOLERANCE


def _symbol_on(db: Session, security_id: int, day: date) -> str | None:
    from swing_trade_ml.services import identity

    ref = identity.get_ref(db, security_id, on_date=day)
    return ref.symbol if ref is not None else None


def _brain_row(
    db: Session, security_id: int, session_date: date, horizon_days: int | None, symbol: str | None
):
    """The newest brain ledger row for the session and horizon, kept only when it is the idea's own score
    (the horizon its run's decision recorded), because the score line holds that one score per day."""
    rows = ledger.history(
        db,
        security_id,
        view="latest",
        horizon_days=horizon_days,
        source="brain",
        since=session_date,
        until=session_date,
    )
    rows = [r for r in rows if r.horizon_days == horizon_days]
    if not rows or symbol is None:
        return rows[-1] if rows else None
    row = max(rows, key=lambda r: r.id)
    decision = db.scalar(
        select(BrainDecision).where(
            BrainDecision.run_id == row.run_ref, BrainDecision.symbol == symbol, BrainDecision.kind == "idea"
        )
    )
    if decision is not None and decision.prediction_horizon_days != horizon_days:
        return None  # another horizon's score is not what the line shows
    return row


def check_stock_session(
    db: Session,
    security_id: int,
    session_date: date,
    horizon_days: int | None,
    *,
    now: datetime,
) -> ScoreConsistency:
    """Compare ledger row, trail point and headline for one stock, session and horizon. Read only."""
    checked: list[str] = []
    skipped: list[str] = []
    found: list[Mismatch] = []
    symbol = _symbol_on(db, security_id, session_date)

    # --- Brain line: ledger row = trail point = Brain headline
    brain_row = _brain_row(db, security_id, session_date, horizon_days, symbol)
    if brain_row is None:
        skipped.append("brain: no brain ledger row for this session and horizon")
    else:
        if symbol is None:
            skipped.append("ledger_vs_trail: the stock had no symbol on that session")
        else:
            checked.append("ledger_vs_trail")
            point = next(
                (
                    p
                    for p in brain_trail(db, symbol, limit=TRAIL_DAYS)
                    if p["date"] == session_date.isoformat()
                ),
                None,
            )
            if point is None:
                found.append(
                    Mismatch(
                        MISSING_TRAIL_POINT,
                        "ledger_vs_trail",
                        horizon_days,
                        brain_row.score,
                        None,
                        f"ledger has a brain score for {session_date}; the score line has no point that day",
                    )
                )
            elif _differs(brain_row.score, point["score"]):
                found.append(
                    Mismatch(
                        VALUE_DIFFERS,
                        "ledger_vs_trail",
                        horizon_days,
                        brain_row.score,
                        point["score"],
                        f"ledger {brain_row.score} but the score line shows {point['score']}",
                    )
                )
        if horizon_days is None:
            skipped.append("ledger_vs_headline: the brain row has no horizon")
        else:
            block = _headline_block(db, security_id, horizon_days, now)
            brain = (block or {}).get("brain_latest")
            if brain is None or brain["session_date"] != session_date:
                skipped.append("ledger_vs_brain_headline: the headline is for another session")
            else:
                checked.append("ledger_vs_brain_headline")
                if _differs(brain_row.score, brain["score"]):
                    found.append(
                        Mismatch(
                            VALUE_DIFFERS,
                            "ledger_vs_brain_headline",
                            horizon_days,
                            brain_row.score,
                            brain["score"],
                            f"ledger {brain_row.score} but the stock read shows {brain['score']}",
                        )
                    )

    # --- Record line: ledger row = research record headline
    if horizon_days is None:
        skipped.append("record: no horizon given")
    else:
        block = _headline_block(db, security_id, horizon_days, now)
        latest = (block or {}).get("latest")
        if latest is None or latest["session_date"] != session_date:
            skipped.append("ledger_vs_record_headline: the headline is for another session")
        else:
            checked.append("ledger_vs_record_headline")
            model = latest.get("model") or {}
            rows = [
                r
                for r in ledger.history(
                    db,
                    security_id,
                    view="latest",
                    horizon_days=horizon_days,
                    since=session_date,
                    until=session_date,
                )
                if r.source != "brain"
                and (r.model_name, r.model_version) == (model.get("name"), model.get("version"))
            ]
            if not rows:
                found.append(
                    Mismatch(
                        MISSING_HEADLINE_LEDGER_ROW,
                        "ledger_vs_record_headline",
                        horizon_days,
                        None,
                        latest["score"],
                        f"the stock read shows {latest['score']} but the ledger has no such row",
                    )
                )
            elif _differs(max(rows, key=lambda r: r.id).score, latest["score"]):
                row = max(rows, key=lambda r: r.id)
                found.append(
                    Mismatch(
                        VALUE_DIFFERS,
                        "ledger_vs_record_headline",
                        horizon_days,
                        row.score,
                        latest["score"],
                        f"ledger {row.score} but the stock read shows {latest['score']}",
                    )
                )
    return ScoreConsistency(
        security_id, session_date, horizon_days, tuple(checked), tuple(skipped), tuple(found)
    )


def _headline_block(db: Session, security_id: int, horizon_days: int, now: datetime) -> dict[str, Any] | None:
    detail = stock_intelligence.detail(
        db, security_id, now=now, include_research=True, horizons=[horizon_days], limit=1, known_by=now
    )
    return None if detail is None else detail["horizons"].get(str(horizon_days))


__all__ = ["TOLERANCE", "Mismatch", "ScoreConsistency", "check_stock_session"]
