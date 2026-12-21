# ruff: noqa: E501 (long explanatory lines)
"""The support bundle: one owner-only, read-only answer to "is the server in good shape, and what is it running?".

Five sections, each built on its own (one that fails says "unavailable" and the rest still answer):

- deployed_commit   the short commit the image was built from (the GIT_SHA the release sets), or "unavailable";
- service_health    reused from the ops digest (services/ops_digest.py): worker, scheduled jobs, data freshness, disk,
                    plus whether the database answers;
- models            the active models in the registry: id, name, version, role, horizon;
- backup            the last model-backup run record: when, how many files kept, how many missing;
- errors            a sanitised summary of the error-watch counters: counts by error kind, never a message.

The rule for every check: a check that cannot be read says "unavailable", never "ok". Only fixed words, counts, ids,
names and times leave this module. It never carries credentials, tokens, private account data, raw log text, file
paths, folder names or infrastructure settings, and it reads no secret setting at all. Nothing is written.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.enums import ModelStatus
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.ml import MLModel
from swing_trade_ml.workers import job_runs

log = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")
OK, ATTENTION, UNAVAILABLE = "ok", "attention", "unavailable"
ERROR_DAYS = 7
MAX_MODELS = 50
BACKUP_STALE_DAYS = 3
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_KIND = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")  # an error kind is a class name, never a message


def _iso_ist(dt: datetime) -> str:
    dt = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    return dt.astimezone(IST).isoformat(timespec="minutes")


def _commit_section() -> dict[str, Any]:
    sha = (os.environ.get("GIT_SHA") or "").strip().lower()
    if not _SHA.match(sha):
        return {"status": UNAVAILABLE, "sha": None}
    return {"status": OK, "sha": sha[:12]}


def _database_ok(db: Session) -> bool:
    try:
        db.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - only "ok" or "unavailable" leaves; the error text never does
        return False


def _health_section(db: Session, now: datetime) -> dict[str, Any]:
    from swing_trade_ml.services import ops_digest

    unreadable = {
        "status": UNAVAILABLE,
        "database": "ok" if _database_ok(db) else UNAVAILABLE,
        "worker_alive": None,
        "run_records_available": None,
        "jobs_needing_a_look": [],
        "data_stale": None,
        "disk": {"status": UNAVAILABLE, "used_pct": None, "free_gb": None},
        "needs_attention": [],
    }
    try:
        digest = ops_digest.build_digest(db, now)
    except Exception:  # noqa: BLE001 - nothing of the failure reaches the answer
        log.warning("support_bundle.digest_failed")
        return unreadable
    jobs = digest.get("scheduler") or {}
    fresh = digest.get("data_freshness") or {}
    disk = digest.get("server_disk") or {}
    jobs_ok = "error" not in jobs
    fresh_ok = "error" not in fresh
    disk_state = disk.get("status")
    out = {
        "database": "ok" if _database_ok(db) else UNAVAILABLE,
        "worker_alive": jobs.get("worker_alive") if jobs_ok else None,
        "run_records_available": jobs.get("run_records_available") if jobs_ok else None,
        "jobs_needing_a_look": [
            {
                "id": j.get("id"),
                "last_status": j.get("last_status"),
                "last_error_kind": j.get("last_error_kind"),
                "last_note": job_runs.safe_note(j.get("last_note")),
                "on_time_state": j.get("on_time_state"),
            }
            for j in (jobs.get("jobs_needing_a_look") or [])
        ]
        if jobs_ok
        else [],
        "data_stale": fresh.get("stale") if fresh_ok else None,
        "disk": {
            "status": disk_state if disk_state in ("ok", "warn") else UNAVAILABLE,
            "used_pct": disk.get("used_pct") if disk_state in ("ok", "warn") else None,
            "free_gb": disk.get("free_gb") if disk_state in ("ok", "warn") else None,
        },
        # The digest's own plain sentences: fixed wording built from counts and ids, no paths or secrets.
        "needs_attention": [str(line) for line in (digest.get("needs_attention") or [])],
    }
    unreadable_part = (
        not jobs_ok
        or not fresh_ok
        or out["disk"]["status"] == UNAVAILABLE
        or out["database"] != "ok"
        or out["run_records_available"] is False
    )
    out["status"] = (
        ATTENTION if (out["needs_attention"] or unreadable_part or not digest.get("all_clear", False)) else OK
    )
    return {"status": out.pop("status"), **out}


def _models_section(db: Session) -> dict[str, Any]:
    rows = db.execute(
        select(MLModel.id, MLModel.name, MLModel.version, MLModel.model_role, MLModel.prediction_horizon_days)
        .where(MLModel.status == ModelStatus.ACTIVE)
        .order_by(MLModel.prediction_horizon_days, MLModel.name, MLModel.id)
        .limit(MAX_MODELS)
    ).all()
    active = [
        {
            "id": r.id,
            "name": r.name,
            "version": r.version,
            "role": r.model_role,
            "horizon_days": r.prediction_horizon_days,
        }
        for r in rows
    ]
    return {"status": OK if active else ATTENTION, "active": active}


def _backup_section(now: datetime) -> dict[str, Any]:
    from pathlib import Path

    from swing_trade_ml.ml.backup import read_run_record

    unavailable = {"status": UNAVAILABLE, "last_run_at": None, "files_kept": None, "missing_count": None}
    folder = settings.MODEL_BACKUP_DIR
    if not folder:
        return unavailable
    record = read_run_record(Path(folder))
    if record is None:
        return unavailable
    ran = record["at"]
    ran = ran if ran.tzinfo else ran.replace(tzinfo=UTC)
    missing = len(record.get("missing") or [])
    stale = (now - ran) > timedelta(days=BACKUP_STALE_DAYS)
    return {
        "status": ATTENTION if (missing or stale) else OK,
        "last_run_at": _iso_ist(ran),
        "files_kept": int(record.get("already_present", 0)) + int(record.get("copied", 0)),
        "missing_count": missing,
    }


def _errors_section(now: datetime) -> dict[str, Any]:
    from swing_trade_ml.core import error_watch

    today: date = now.astimezone(IST).date()
    days = [today - timedelta(days=i) for i in range(ERROR_DAYS)]
    try:
        counts = error_watch.counts_for(days)
    except Exception:  # noqa: BLE001 - an unreadable counter is "unavailable", never "no errors"
        return {"status": UNAVAILABLE, "total": None, "by_kind": {}}
    by_kind: dict[str, int] = {}
    for per_day in counts.values():
        for kind, n in per_day.items():
            if _KIND.match(kind):
                by_kind[kind] = by_kind.get(kind, 0) + int(n)
    total = sum(by_kind.values())
    return {"status": ATTENTION if total else OK, "total": total, "by_kind": dict(sorted(by_kind.items()))}


def _safe(name: str, fn, fallback: dict[str, Any], *args) -> dict[str, Any]:
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - one broken section must not hide the rest, and says nothing of why
        log.warning("support_bundle.section_failed", section=name)
        return fallback


def build_bundle(db: Session, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    return {
        "generated_at": _iso_ist(now),
        "note": "Read-only. A check that could not be read says unavailable, never ok. Nothing private is included.",
        "deployed_commit": _safe("commit", _commit_section, {"status": UNAVAILABLE, "sha": None}),
        "service_health": _safe(
            "health",
            _health_section,
            {"status": UNAVAILABLE, "needs_attention": []},
            db,
            now,
        ),
        "models": _safe("models", _models_section, {"status": UNAVAILABLE, "active": []}, db),
        "backup": _safe(
            "backup",
            _backup_section,
            {"status": UNAVAILABLE, "last_run_at": None, "files_kept": None, "missing_count": None},
            now,
        ),
        "errors": _safe(
            "errors", _errors_section, {"status": UNAVAILABLE, "total": None, "by_kind": {}}, now
        ),
    }
