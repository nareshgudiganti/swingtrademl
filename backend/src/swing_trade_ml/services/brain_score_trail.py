# ruff: noqa: E501 (long explanatory lines)
"""The brain's own score for one stock, one point per Indian calendar day (read-only, display only).

The stock page's headline number is the brain's score. The brain loads ONE model for every stock
(`swing_classifier`), while the cap-tier daily check scores a mid- or small-size stock with that tier's own
model. Those are different models, so their numbers differ for the same stock on the same day (DEEPAKNTR on
16 Nov 2026: brain 82, mid-size model 45). The line next to the headline is therefore built from the brain's
own scores, never from the daily check. They are read from the append-only score ledger (one history per stock,
keyed by `security_id`); the brain's stored decisions only fill days the ledger has no row for yet. Nothing here
changes a decision.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import String, cast, select
from sqlalchemy.orm import Session

from swing_trade_ml.db.models.brain import BrainDecision, BrainRun

IST = ZoneInfo("Asia/Kolkata")
_MODEL_RE = re.compile(r"active model \(([^)]+)\)", re.IGNORECASE)
_SOURCE_RE = re.compile(r"score_source=(\w+)")


def model_from_reasons(reasons: list[Any] | None) -> str | None:
    """The model the brain's stored line names ("The active model (swing_classifier v2) ..."), or None."""
    for r in reasons or []:
        m = _MODEL_RE.search(str(r))
        if m:
            return m.group(1)
    return None


def _run_models(db: Session, run_ids: set[str]) -> dict[str, str]:
    """The model each run loaded, read from any of its rows that names it (one run = one model)."""
    found: dict[str, str] = {}
    if not run_ids:
        return found
    for run_id, reasons in db.execute(
        select(BrainDecision.run_id, BrainDecision.reasons).where(
            BrainDecision.run_id.in_(run_ids),
            cast(BrainDecision.reasons, String).like("%active model (%"),
        )
    ):
        if run_id not in found:
            model = model_from_reasons(reasons)
            if model:
                found[run_id] = model
    return found


def _ledger_points(
    db: Session, security_id: int, limit: int, as_known_at: datetime | None = None
) -> dict[str, tuple[str | None, float, str]]:
    """day -> (run id, score, model) from the append-only score ledger (source `brain`): the newest revision of
    each session, one point per session. When a session has several horizons the one the newest row has wins,
    so a line never zig-zags between two questions. A `missing` or scoreless row is a gap, never a point."""
    from swing_trade_ml.services.identity import ledger
    from swing_trade_ml.services.score_history import bounded_ledger_history

    rows = sorted(
        bounded_ledger_history(db, security_id, limit, as_of=as_known_at, view="all", source="brain"),
        key=lambda r: (r.session_date, r.id),
        reverse=True,
    )
    newest: dict[Any, Any] = {}
    for row in rows:  # newest first: the first row of a (session, horizon) is its latest revision
        newest.setdefault((row.session_date, row.horizon_days), row)
    if not newest:
        return {}
    wanted = max(newest.values(), key=lambda r: (r.session_date, r.id)).horizon_days
    by_session: dict[Any, Any] = {}
    for (session, horizon), row in sorted(newest.items(), key=lambda kv: kv[0][0], reverse=True):
        if row.status != ledger.LEDGER_SCORED or row.score is None:
            continue
        kept = by_session.get(session)
        if kept is None or (horizon == wanted and kept.horizon_days != wanted):
            by_session[session] = row
    points: dict[str, tuple[str | None, float, str]] = {}
    for session in sorted(by_session, reverse=True)[:limit]:
        row = by_session[session]
        model = f"{row.model_name} {row.model_version}".strip() if row.model_name else ""
        points[session.isoformat()] = (row.run_ref, row.score, model)
    return points


def _decision_points(
    db: Session, symbol: str, limit: int, as_known_at: datetime | None = None
) -> dict[str, tuple[str, float, str | None]]:
    """day -> (run id, score, model) from the brain's stored decisions: the newest finished live run of each IST
    day. Only the fallback for days the ledger has no row for yet."""
    stood = [BrainRun.status == "done"]
    if as_known_at is not None:  # only runs finished by then; one superseded later still stood then
        stood = [BrainRun.status.in_(("done", "superseded")), BrainRun.finished_at <= as_known_at]
    rows = db.execute(
        select(BrainDecision.run_id, BrainDecision.confidence, BrainDecision.reasons, BrainRun.started_at)
        .join(BrainRun, BrainRun.id == BrainDecision.run_id)
        .where(
            BrainDecision.symbol == symbol,
            BrainDecision.kind == "idea",
            BrainDecision.confidence.is_not(None),
            *stood,
            BrainRun.live.is_(True),
        )
        .order_by(BrainRun.started_at.desc())
        .limit(limit * 6)  # headroom: several runs can share one day
    ).all()
    by_day: dict[str, tuple[str, float, str | None]] = {}
    for run_id, confidence, reasons, started_at in rows:
        day = started_at.astimezone(IST).date().isoformat()
        if day not in by_day:  # newest first, so the first row of a day is its latest run
            by_day[day] = (run_id, confidence, model_from_reasons(reasons))
        if len(by_day) >= limit:
            break
    return by_day


def ledger_point_on(
    db: Session, security_id: int | None, day: date, book: str, run_id: str | None
) -> dict[str, Any]:
    """The score the ledger holds for one stock from `run_id`, the run shown for one past IST day
    (V2-M02-T03). Read only.

    Only that run's own row, written by 23:59:59.999999 IST on `day`, counts. The ledger's duplicate check
    has no book or run in its key, so a run that scored what was already recorded wrote no row of its own, and
    an older row is never passed off as its score. A run whose ledger write lands after 00:00 IST on the next
    day reads "not recorded" for `day`. Nothing recorded, or a gap row, is never 0 and never another day.
    A stock that is both an idea and a holding in the run has two rows: the idea's is read, like the stored
    "why" shown beside it (`strategies.brain.todays_decisions`).
    `score_source` follows the decision's own rule (None = not a model score)."""
    from swing_trade_ml.services.identity import ledger

    point = {
        "recorded": False,
        "date": day.isoformat(),
        "score": None,
        "score_source": None,
        "model_version": None,
        "note": "not recorded",
    }
    if security_id is None or run_id is None:
        return point
    end_of_day = datetime.combine(day + timedelta(days=1), time(0), tzinfo=IST) - timedelta(microseconds=1)
    # Every revision: "latest" could be another run's or another book's row and would hide this run's.
    rows = ledger.history(
        db, security_id, view="all", source="brain", since=day, until=day, written_by=end_of_day
    )
    own = [r for r in rows if r.run_ref == run_id]
    row = max(own, key=lambda r: ((r.note or "").find("brain idea;") >= 0, r.id), default=None)
    if row is None:
        # The ledger has no book column; append_from_brain_run puts the book in `scan_key`.
        if any(r.scan_key == f"brain:nightly:{day.isoformat()}:{book}" for r in rows):
            point["note"] = "not recorded for this run by the end of the day"
        return point
    if row.status != ledger.LEDGER_SCORED or row.score is None:
        return point
    source = _SOURCE_RE.search(row.note or "")
    return {
        "recorded": True,
        "date": day.isoformat(),
        "score": row.score,
        "score_source": source.group(1) if source and source.group(1) != "unknown" else None,
        "model_version": _run_models(db, {run_id}).get(run_id),
        "note": None,
    }


def brain_trail(
    db: Session, symbol: str, limit: int = 30, *, as_known_at: datetime | None = None
) -> list[dict[str, Any]]:
    """Oldest-first {date, score, model_version}, one point per day, from ONE history for the stock.

    The score ledger (keyed by the stock's `security_id`, so a renamed stock keeps its days) is the source;
    the brain's stored decisions only fill days the ledger has no row for yet (the ledger backfill runs after a
    deploy). A run the ledger already holds is never read twice from the decisions.

    `as_known_at` (timezone-aware): the line as it stood then. Only ledger rows written and runs finished by then
    count, and the last day is at most that IST date. None (the default) is today's line."""
    from swing_trade_ml.services import identity

    today = (as_known_at or datetime.now(IST)).astimezone(IST).date()
    security_id = identity.resolve(db, symbol=symbol, on_date=today)
    ledger = _ledger_points(db, security_id, limit, as_known_at) if security_id is not None else {}
    covered = {run for run, _, _ in ledger.values() if run}
    fallback = {
        day: point
        for day, point in _decision_points(db, symbol, limit, as_known_at).items()
        if point[0] not in covered
    }
    merged: dict[str, tuple[str | None, float, str | None]] = {**fallback, **ledger}  # the ledger wins a day
    days = sorted(merged)[-limit:]
    missing = {run for day in days for run, _, model in [merged[day]] if not model and run}
    run_models = _run_models(db, missing)
    return [
        {"date": day, "score": score, "model_version": model or run_models.get(run_id)}
        for day in days
        for run_id, score, model in [merged[day]]
    ]
