"""Admin > Jobs: every scheduled job, its schedule, last run and next run. Owner only, read only.

The job list (schedule, next run) comes from the worker's heartbeat snapshot; the last runs come from
Redis, written by the worker's listener (workers/job_runs.py). Nothing here can start or change a job.

`/ingest` shows the last price-download report (#357): which stocks are missing the session's candle, why,
and what to do. The ingest jobs write it (services/ingest_report.py); this only reads it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends

from swing_trade_ml.api.deps import require_owner
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import scan_readiness
from swing_trade_ml.services.ingest_report import REASON_TEXT, next_step
from swing_trade_ml.workers import heartbeat, job_runs
from swing_trade_ml.workers.scheduler import list_jobs

router = APIRouter(prefix="/admin/jobs", tags=["admin-jobs"], dependencies=[Depends(require_owner)])

_RUN_FIELDS = (
    "last_started_at",
    "last_finished_at",
    "last_duration_s",
    "last_status",
    "last_error_kind",
    "running_since",
    "last_missed_at",
    "last_skipped_at",
)


@router.get("")
def scheduled_jobs() -> dict[str, Any]:
    registered = {j["id"]: j for j in list_jobs() if j.get("id")}
    runs, runs_available = job_runs.read_runs()
    rows = []
    for job_id in sorted(set(registered) | set(runs), key=job_runs.order_key):
        job = registered.get(job_id)
        run = runs.get(job_id, {})
        name, about = job_runs.label_for(job_id)
        trigger = job.get("trigger") if job else None
        rows.append(
            {
                "id": job_id,
                "name": name,
                "about": about,
                "registered": job is not None,
                "schedule": job_runs.describe_schedule(trigger) if trigger else None,
                "next_run": job.get("next_run") if job else None,
                **{f: run.get(f) for f in _RUN_FIELDS},
            }
        )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "worker_alive": heartbeat.is_alive(),
        "runs_available": runs_available,
        "jobs": rows,
    }


def _missing_row(item: Any) -> dict[str, str]:
    item = item if isinstance(item, dict) else {}
    reason = item.get("reason")
    if reason not in REASON_TEXT:
        reason = "unknown"
    return {
        "symbol": str(item.get("symbol") or "?"),
        "reason": reason,
        "reason_text": REASON_TEXT[reason],
        "next_step": next_step(reason),
    }


_STOCK_STATUSES = ("fetched", "current", "failed")


def _stock_rows(stocks: Any) -> list[dict[str, Any]]:
    """One row per stock: symbol, status, and a known reason for a failed one. Rows that are not
    well-formed are dropped; nothing else in a row is passed on (never error text)."""
    rows = []
    for item in stocks if isinstance(stocks, list) else []:
        if not isinstance(item, dict) or not item.get("symbol") or item.get("status") not in _STOCK_STATUSES:
            continue
        reason = None
        if item["status"] == "failed":
            reason = item.get("reason") if item.get("reason") in REASON_TEXT else "unknown"
        rows.append({"symbol": str(item["symbol"]), "status": item["status"], "reason": reason})
    return rows


@router.get("/ingest")
def ingest_status() -> dict[str, Any]:
    """The last price-download report, for Admin > Jobs: listed fields only, never error text.

    `is_current` says whether the record is for the session the app expects now; an older record (no
    download yet today) must not be shown as today's. `stocks` is one row per eligible stock:
    fetched / already current / failed with its reason."""
    current_session = scan_readiness.target_session(datetime.now(UTC)).isoformat()
    record = heartbeat.read_last_ingest()
    if not isinstance(record, dict):
        return {
            "available": False,
            "target_session": None,
            "last_run_at": None,
            "trigger": None,
            "attempts": None,
            "eligible_count": None,
            "fetched": None,
            "current": None,
            "missing_count": 0,
            "missing": [],
            "last_full_success_at": None,
            "alert_sent_at": None,
            "all_in": False,
            "current_session": current_session,
            "is_current": False,
            "stocks": [],
        }
    failed = record.get("failed")
    missing = [_missing_row(f) for f in failed] if isinstance(failed, list) else []
    return {
        "available": True,
        "target_session": record.get("target_session"),
        "last_run_at": record.get("ts"),
        "trigger": record.get("trigger"),
        "attempts": record.get("attempts"),
        "eligible_count": record.get("eligible_count"),
        "fetched": record.get("fetched"),
        "current": record.get("current"),
        "missing_count": len(missing),
        "missing": missing,
        "last_full_success_at": record.get("last_full_success_ts"),
        "alert_sent_at": record.get("alert_sent_at"),
        "all_in": not missing,
        "current_session": current_session,
        "is_current": record.get("target_session") == current_session,
        "stocks": _stock_rows(record.get("stocks")),
    }


# ---------------------------------------------------------------- the 15:45 scheduled scan --

# Which scheduled job wrote the scan record, by the record's `trigger`. A manual scan has no job.
_SCAN_JOB_FOR_TRIGGER = {
    "scheduled": "signal_scan",
    "retry": "scan_retry",
    "recovery": "scan_recovery",
    "manual": None,
}
_SCAN_STATUSES = ("not_started", "waiting", "running", "partial", "complete", "gave_up", "interrupted")


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _ist_day(iso: Any) -> str | None:
    """The India-time date of an ISO time, or None if it is not one."""
    if not isinstance(iso, str):
        return None
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(IST).date().isoformat()


_SCHEDULED_FIELDS = (
    "last_started_at",
    "last_finished_at",
    "last_status",
    "last_error_kind",
    "last_missed_at",
    "running_since",
)


def _scheduled_run(run: Any, session: str) -> dict[str, Any]:
    run = run if isinstance(run, dict) else {}
    out: dict[str, Any] = {f: _str_or_none(run.get(f)) for f in _SCHEDULED_FIELDS}
    # The 15:45 run for a session starts on that session's own day (IST).
    out["ran_for_session"] = _ist_day(out["last_started_at"]) == session
    out["missed_for_session"] = _ist_day(out["last_missed_at"]) == session
    return out


def _scan_result(record: dict[str, Any], session: str) -> dict[str, Any]:
    status = record.get("status")
    prices_ready = record.get("prices_ready")
    return {
        "target_session": _str_or_none(record.get("target_session")),
        "is_current": record.get("target_session") == session,
        "trigger": record.get("trigger") if record.get("trigger") in _SCAN_JOB_FOR_TRIGGER else None,
        "status": status if status in _SCAN_STATUSES else None,
        "recorded_at": _str_or_none(record.get("ts")),
        "attempts": _int_or_none(record.get("attempts")),
        "prices_ready": prices_ready if isinstance(prices_ready, bool) else None,
        "required_count": _int_or_none(record.get("required_count")),
        "arrived_count": _int_or_none(record.get("arrived_count")),
        "missing_count": _int_or_none(record.get("missing_count")),
        # Every stock the strategies looked at, stale ones included (services/engine.py counts them all).
        "stocks_checked": _int_or_none(record.get("instruments_evaluated")),
        "signals_generated": _int_or_none(record.get("signals_generated")),
        "skipped_stale_count": _int_or_none(record.get("skipped_stale_count")),
        # The scan stores only how many stocks raised an error; the messages stay in the log and the alert.
        "error_count": _int_or_none(record.get("errors")),
        # The scan's own plain-English reason (prices late, deadline passed); never an error message.
        "reason": _str_or_none(record.get("waiting_reason")),
    }


@router.get("/scan")
def scan_status() -> dict[str, Any]:
    """The 15:45 scheduled scan, for Admin > Jobs: did it run for the session, on that session's prices,
    how many stocks it checked or skipped as stale, and why it waited or failed. Read only.

    `scheduled` is the 15:45 job's last run (Redis). `latest` is the last scan record (`.last_scan.json`),
    which a retry, the start-up recovery or a manual scan may have written instead; then `latest_run` names
    that run so it is shown apart from the scheduled one. Listed fields only, never error text."""
    session = scan_readiness.target_session(datetime.now(UTC)).isoformat()
    runs, runs_available = job_runs.read_runs()
    runs = runs if isinstance(runs, dict) else {}
    record = heartbeat.read_last_scan()
    latest = _scan_result(record, session) if isinstance(record, dict) else None
    latest_run = None
    if latest and latest["trigger"] not in (None, "scheduled"):
        job_id = _SCAN_JOB_FOR_TRIGGER[latest["trigger"]]
        run = runs.get(job_id) if job_id else None
        run = run if isinstance(run, dict) else {}
        latest_run = {
            "trigger": latest["trigger"],
            "job_id": job_id,
            "last_started_at": _str_or_none(run.get("last_started_at")),
            "last_status": _str_or_none(run.get("last_status")),
            "last_error_kind": _str_or_none(run.get("last_error_kind")),
        }
    return {
        "current_session": session,
        "runs_available": runs_available,
        "scheduled": _scheduled_run(runs.get("signal_scan"), session),
        "latest": latest,
        "latest_run": latest_run,
    }
