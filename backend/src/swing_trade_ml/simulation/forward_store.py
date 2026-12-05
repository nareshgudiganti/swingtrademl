"""Reads and writes of the forward observation tables (#284). The only code that imports those models.

A complete or late day is final: `forward.process_day` never writes it again. Nothing here commits."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from swing_trade_ml.simulation.ledger import Bar, Candidate

DONE = ("complete", "late")


def _m():
    from swing_trade_ml.db.models import simulation_forward as m

    return m


WRITE_LOCK_ID = 284_002  # not the evening job's own lock, which is held on another connection


def lock(db: Any) -> None:
    """One day is written by one transaction at a time, whoever calls (job or command line)."""
    from sqlalchemy import text

    db.execute(text("select pg_advisory_xact_lock(:id)"), {"id": WRITE_LOCK_ID})


def create_run(db: Any, run_key: str, config: dict) -> None:
    db.add(_m().SimForwardRun(run_key=run_key, config=config, active=True))
    db.flush()


def get_config(db: Any, run_key: str) -> dict | None:
    row = db.get(_m().SimForwardRun, run_key)
    return None if row is None else dict(row.config)


def active_runs(db: Any) -> list[str]:
    from sqlalchemy import select

    run = _m().SimForwardRun
    return list(db.scalars(select(run.run_key).where(run.active.is_(True)).order_by(run.run_key)))


def set_active(db: Any, run_key: str, active: bool) -> bool:
    row = db.get(_m().SimForwardRun, run_key)
    if row is None:
        return False
    row.active = active
    db.flush()
    return True


def job_days(db: Any, run_key: str) -> dict[str, Any]:
    from sqlalchemy import select

    day = _m().SimJobDay
    rows = db.scalars(select(day).where(day.run_key == run_key).order_by(day.session_date))
    return {r.session_date.isoformat(): r for r in rows}


def set_job_day(db: Any, run_key: str, session: str, status: str, **fields: Any) -> None:
    from sqlalchemy import func, select

    day = _m().SimJobDay
    when = date.fromisoformat(session)
    row = db.scalar(select(day).where(day.run_key == run_key, day.session_date == when))
    if row is None:
        row = day(run_key=run_key, session_date=when)
        db.add(row)
    row.status = status
    for name, value in fields.items():
        setattr(row, name, value)
    row.updated_at = func.now()
    db.flush()


def save_inputs(db: Any, run_key: str, session: str, bars: Mapping[int, Bar]) -> None:
    when = date.fromisoformat(session)
    for sid, bar in sorted(bars.items()):
        db.add(
            _m().SimInput(
                run_key=run_key,
                session_date=when,
                security_id=sid,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
            )
        )
    db.flush()


def load_bars(db: Any, run_key: str) -> dict[int, dict[str, Bar]]:
    from sqlalchemy import select

    inp = _m().SimInput
    out: dict[int, dict[str, Bar]] = {}
    for r in db.scalars(select(inp).where(inp.run_key == run_key)):
        out.setdefault(r.security_id, {})[r.session_date.isoformat()] = Bar(r.open, r.high, r.low, r.close)
    return out


def save_decisions(db: Any, run_key: str, session: str, scope: str, picks: Sequence[Candidate]) -> None:
    when = date.fromisoformat(session)
    for c in picks:
        db.add(
            _m().SimDecision(
                run_key=run_key,
                session_date=when,
                scope=scope,
                security_id=c.security_id,
                symbol=c.symbol,
                score=c.score,
                sector=c.sector,
                block_reason=c.block_reason,
                rule_ref=c.rule_ref,
                prediction_id=c.prediction_id,
                provenance=c.provenance,
            )
        )
    db.flush()


def load_decisions(db: Any, run_key: str) -> dict[str, dict[str, list[Candidate]]]:
    """scope -> decision session -> picks, as stored."""
    from sqlalchemy import select

    dec = _m().SimDecision
    out: dict[str, dict[str, list[Candidate]]] = {}
    for r in db.scalars(select(dec).where(dec.run_key == run_key).order_by(dec.session_date, dec.id)):
        out.setdefault(r.scope, {}).setdefault(r.session_date.isoformat(), []).append(
            Candidate(
                security_id=r.security_id,
                symbol=r.symbol,
                score=r.score,
                sector=r.sector,
                block_reason=r.block_reason,
                rule_ref=r.rule_ref,
                prediction_id=r.prediction_id,
                provenance=r.provenance,
            )
        )
    return out


def save_checks(db: Any, run_key: str, session: str, checks: Sequence[Mapping[str, Any]]) -> None:
    when = date.fromisoformat(session)
    for check in checks:
        db.add(_m().SimCheck(run_key=run_key, session_date=when, **check))
    db.flush()


REVIEW_STATUSES = ("not_reviewed", "reviewed", "issue", "follow_up")


def save_review(db: Any, run_key: str, session: date, status: str, comment: str, issue_ref: str) -> bool:
    """The owner's note on one processed day. False when the observation has no such day."""
    from sqlalchemy import func, select

    m = _m()
    job = m.SimJobDay
    if db.scalar(select(job.id).where(job.run_key == run_key, job.session_date == session)) is None:
        return False
    review = m.SimReview
    row = db.scalar(select(review).where(review.run_key == run_key, review.session_date == session))
    if row is None:
        row = review(run_key=run_key, session_date=session)
        db.add(row)
    row.status, row.comment, row.issue_ref = status, comment, issue_ref
    row.updated_at = func.now()
    db.flush()
    return True
