# ruff: noqa: E501 (long explanatory lines)
"""The scan record and the per-horizon ranks, written once per day after the final pass (#260).

For the FINAL evening pass of a session this writes, for each horizon (5, 10, 15):

* one `scan_runs` row: how many followed stocks were expected, how many were scored, how many had an old candle, how
  many an active model did not score, which were skipped (and why), and which model versions produced the scores;
* one `horizon_ranks` row per recorded score: where the stock ranked among the day's scored stocks (1 = best, ties
  share a rank).

Rules, in plain words:
* A score may rank a horizon only if its model was trained for that same horizon (the #385 guard,
  `brain/horizons/guard.py`). The 5-session score is never borrowed for 10 or 15 sessions. Where no model of that
  horizon exists (10D and 15D today) the pass still records a `scan_runs` row that says "no ranking model for this
  horizon", and no ranks.
* Read-only on everything that exists: it reads `horizon_records`, `ml_models`, `instruments` and `candles`. It
  changes no score, no record, no signal, no order. It writes only `scan_runs` and `horizon_ranks`, which are
  add-only (a database trigger refuses update and delete), so a rerun of the same pass writes nothing new. If a horizon has a model but the session's records do not exist yet
  (the writer ran early), nothing is written for it, so a later run can write the real pass.
* The record is the same pass the 5-session record job calls final (21:30 IST); this job runs a quarter hour later so
  the records it ranks exist. The 15:45 signal scan is not recorded here (owner decision 3: later). No backfill
  (owner decision 5: later).

Registered only when `SCAN_RANK_WRITER_ENABLED` is true (default false); wired in
`workers/scheduler.py::add_scan_rank_job`. Nothing runs until the owner switches it on.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from apscheduler.triggers.cron import CronTrigger
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.brain.horizons.guard import horizon_refusal
from swing_trade_ml.core.config import REPO_ROOT
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST, last_closed_trading_day
from swing_trade_ml.db.models.horizon import HorizonRecordRow
from swing_trade_ml.db.models.market import Candle, Instrument
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.db.models.scan import HorizonRankRow, ScanRunRow
from swing_trade_ml.services.identity import resolve

log = get_logger(__name__)

HORIZONS = (5, 10, 15)
FINAL_PASS_NO = 3  # the evening scoring job runs three times a day; ranks are written for the last one only
JOB_ID = "scan_rank_final"
# A quarter hour after the 5-session record job's final pass (21:30 IST), so its records exist.
SCHEDULE = {"day_of_week": "mon-fri", "hour": 21, "minute": 45}


class ScanRankSettings(BaseSettings):
    """Its own switch, so nothing about it lives in the shared Settings class. Off unless the owner turns it on."""

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", REPO_ROOT / "backend" / ".env"),
        env_prefix="SCAN_RANK_WRITER_",
        extra="ignore",
        case_sensitive=False,
    )

    ENABLED: bool = False


def enabled() -> bool:
    return bool(ScanRankSettings().ENABLED)


def no_model_text(horizon: int) -> str:
    return f"no ranking model for the {horizon}-session horizon"


@dataclass
class HorizonSummary:
    horizon: int
    scan_key: str
    written: bool = False  # False = this pass was already recorded (a rerun): nothing was written
    scan_run_id: int | None = None
    universe: int = 0
    scored: int = 0
    stale: int = 0
    missing: int = 0
    skipped: int = 0
    ranked: int = 0
    no_model: bool = False
    records_not_ready: bool = (
        False  # a model exists but the session's records are not there yet: nothing written
    )
    skipped_symbols: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "horizon": self.horizon,
            "scan_key": self.scan_key,
            "written": self.written,
            "universe": self.universe,
            "scored": self.scored,
            "stale": self.stale,
            "missing": self.missing,
            "skipped": self.skipped,
            "ranked": self.ranked,
            "no_model": self.no_model,
            "records_not_ready": self.records_not_ready,
        }


def competition_ranks(scores: list[float]) -> list[int]:
    """1 = highest score; equal scores share a rank and the next rank skips ("1, 1, 3")."""
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    ranks = [0] * len(scores)
    prev: float | None = None
    rank = 0
    for position, i in enumerate(order, start=1):
        if prev is None or scores[i] != prev:
            rank = position
            prev = scores[i]
        ranks[i] = rank
    return ranks


def _followed(db: Session) -> list[Instrument]:
    return list(
        db.scalars(
            select(Instrument)
            .where(
                Instrument.is_watchlisted.is_(True),
                Instrument.is_active.is_(True),
                Instrument.instrument_type == "EQ",
            )
            .order_by(Instrument.tradingsymbol)
        )
    )


def _last_candle_dates(db: Session, instrument_ids: list[int]) -> dict[int, date]:
    if not instrument_ids:
        return {}
    rows = db.execute(
        select(Candle.instrument_id, func.max(Candle.ts))
        .where(Candle.interval == "day", Candle.instrument_id.in_(instrument_ids))
        .group_by(Candle.instrument_id)
    ).all()
    return {iid: ts.astimezone(IST).date() for iid, ts in rows}


def _eligible_models(db: Session, horizon: int) -> dict[int, MLModel]:
    """Active models trained for exactly this horizon. The guard decides; a model with no recorded horizon never does."""
    models = db.scalars(select(MLModel).where(MLModel.status == ModelStatus.ACTIVE)).all()
    return {m.id: m for m in models if horizon_refusal(m.name, m.prediction_horizon_days, horizon) is None}


def _latest_scored_records(
    db: Session, session: date, horizon: int, model_ids: set[int]
) -> list[HorizonRecordRow]:
    """The newest revision of every scored record of this session and horizon from an eligible model."""
    if not model_ids:
        return []
    rows = db.scalars(
        select(HorizonRecordRow)
        .where(
            HorizonRecordRow.session_date == session,
            HorizonRecordRow.horizon_days == horizon,
            HorizonRecordRow.model_id.in_(model_ids),
        )
        .order_by(HorizonRecordRow.id)
    ).all()
    newest: dict[tuple[int, int, str], HorizonRecordRow] = {}
    for row in rows:
        key = (row.security_id, row.model_id, row.model_version)
        if key not in newest or row.revision > newest[key].revision:
            newest[key] = row
    return [r for r in newest.values() if r.score is not None and r.decision != "NO_DECISION"]


def _any_records(db: Session, session: date, horizon: int, model_ids: set[int]) -> bool:
    """Whether the record job has written anything (even a "no decision") for this session and horizon yet."""
    return (
        db.scalar(
            select(HorizonRecordRow.id)
            .where(
                HorizonRecordRow.session_date == session,
                HorizonRecordRow.horizon_days == horizon,
                HorizonRecordRow.model_id.in_(model_ids),
            )
            .limit(1)
        )
        is not None
    )


def _write_horizon(
    db: Session,
    session: date,
    horizon: int,
    followed: list[Instrument],
    last_candle: dict[int, date],
    started_at: datetime,
) -> HorizonSummary:
    scan_key = f"h{horizon}:{session}"
    summary = HorizonSummary(horizon, scan_key, universe=len(followed))
    exists = db.scalar(
        select(ScanRunRow.id).where(
            ScanRunRow.scan_key == scan_key,
            ScanRunRow.horizon_days == horizon,
            ScanRunRow.pass_no == FINAL_PASS_NO,
        )
    )
    if exists is not None:
        summary.scan_run_id = exists
        return summary

    models = _eligible_models(db, horizon)
    if models and not _any_records(db, session, horizon, set(models)):
        # The pass is add-only, so recording it now would freeze an empty pass for good. Wait for the records.
        summary.records_not_ready = True
        log.info("scan_rank.records_not_ready", session=str(session), horizon=horizon)
        return summary
    records = _latest_scored_records(db, session, horizon, set(models))
    versions: list[str]
    if not models:
        summary.no_model = True
        versions = [no_model_text(horizon)]
    else:
        versions = sorted(f"{m.id}:{m.name}:{m.version}" for m in models.values())
        scored_security = {r.security_id for r in records}
        skipped: list[str] = []
        for inst in followed:
            security_id = resolve(db, token=str(inst.instrument_token))
            if security_id is None:
                skipped.append(f"{inst.tradingsymbol}: no stock identity")
            elif security_id in scored_security:
                summary.scored += 1
            elif last_candle.get(inst.id) is None or last_candle[inst.id] < session:
                summary.stale += 1
            else:
                summary.missing += 1
        summary.skipped = len(skipped)
        summary.skipped_symbols = sorted(skipped)

    run_id = db.execute(
        pg_insert(ScanRunRow)
        .values(
            scan_key=scan_key,
            session_date=session,
            horizon_days=horizon,
            pass_no=FINAL_PASS_NO,
            is_final=True,
            universe_count=summary.universe,
            scored_count=summary.scored,
            stale_count=summary.stale,
            missing_count=summary.missing,
            skipped_count=summary.skipped,
            skipped_symbols=json.dumps(summary.skipped_symbols),
            model_versions=json.dumps(versions),
            started_at=started_at,
        )
        .on_conflict_do_nothing()
        .returning(ScanRunRow.id)
    ).scalar_one_or_none()
    if run_id is None:  # another writer recorded this pass a moment ago
        return summary
    summary.written = True
    summary.scan_run_id = run_id

    by_model: dict[int, list[HorizonRecordRow]] = {}
    for record in records:
        by_model.setdefault(record.model_id, []).append(record)
    for model_id in sorted(by_model):
        cohort = sorted(by_model[model_id], key=lambda r: (-r.score, r.id))
        ranks = competition_ranks([r.score for r in cohort])
        for record, rank_no in zip(cohort, ranks, strict=True):
            added = db.execute(
                pg_insert(HorizonRankRow)
                .values(
                    horizon_record_id=record.id,
                    security_id=record.security_id,
                    session_date=session,
                    horizon_days=horizon,
                    model_id=model_id,
                    rank_no=rank_no,
                    cohort_size=len(cohort),
                    rank_revision=1,
                    scan_run_id=run_id,
                    source="live",
                )
                .on_conflict_do_nothing()
                .returning(HorizonRankRow.id)
            ).scalar_one_or_none()
            if added is not None:
                summary.ranked += 1
    return summary


def write_final_pass(db: Session, session: date, *, now: datetime | None = None) -> list[HorizonSummary]:
    """Record the final pass of one market session for 5, 10 and 15. Safe to run again: a pass already recorded is left
    as it is. Does not commit."""
    started_at = now or datetime.now(UTC)
    followed = _followed(db)
    last_candle = _last_candle_dates(db, [i.id for i in followed])
    return [_write_horizon(db, session, h, followed, last_candle, started_at) for h in HORIZONS]


def job_scan_rank_final(now: datetime | None = None) -> list[dict[str, Any]] | None:
    """The final pass for the last closed session. Never raises into the worker."""
    from swing_trade_ml.db.session import session_scope

    try:
        session = last_closed_trading_day(now or datetime.now(UTC))
        with session_scope() as db:
            result = [s.as_dict() for s in write_final_pass(db, session, now=now)]
        log.info("scan_rank.final", session=str(session), horizons=result)
        return result
    except Exception as exc:  # noqa: BLE001
        log.error("scan_rank.final_failed", error_kind=type(exc).__name__)
        return None


def register(target) -> bool:
    """Add the job to a scheduler ONLY when SCAN_RANK_WRITER_ENABLED is true. Returns whether it did."""
    if not enabled():
        return False
    target.add_job(
        job_scan_rank_final,
        CronTrigger(timezone=IST, **SCHEDULE),
        id=JOB_ID,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    return True
