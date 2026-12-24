"""Admin > Jobs: every scheduled job, its schedule, last run and next run. Owner only, read only.

The job list (schedule, next run) comes from the worker's heartbeat snapshot; the last runs come from
Redis, written by the worker's listener (workers/job_runs.py). Nothing here can start or change a job.

`/ingest` shows the last price-download report (#357): which stocks are missing the session's candle, why,
and what to do. The ingest jobs write it (services/ingest_report.py); this only reads it.

`/feed-revisions` shows, for each NSE files job's latest run, how many stored rows NSE sent a different value
for (V2-M01-T09 S3, detect only). The numbers come from that job's last-run record; no history is stored.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends

from swing_trade_ml.api.deps import DbSession, require_owner
from swing_trade_ml.core.market_session import last_closed_trading_day
from swing_trade_ml.services import nightly_interrupted, required_jobs, scan_readiness, scan_summary
from swing_trade_ml.services.ingest_report import REASON_TEXT, next_step
from swing_trade_ml.services.job_overdue import job_on_time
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
    "last_note",  # #404: why a run that finished did nothing (e.g. model backup with no folder set)
)


@router.get("")
def scheduled_jobs(db: DbSession) -> dict[str, Any]:
    registered = {j["id"]: j for j in list_jobs() if j.get("id")}
    runs, runs_available = job_runs.read_runs()
    worker_alive = heartbeat.is_alive()
    now = datetime.now(UTC)
    expected = last_closed_trading_day(now)
    try:
        finished = nightly_interrupted.finished_day(db)
    except Exception:  # noqa: BLE001 - the page must load during an incident (database down): no label then
        finished = _NO_LABEL
    required = required_jobs.required_jobs()
    # An empty snapshot means the worker's list is unknown (restarting, heartbeat gone): never alarm on that.
    snapshot_known = bool(registered)
    rows = []
    for job_id in sorted(set(registered) | set(runs) | set(required), key=job_runs.order_key):
        job = registered.get(job_id)
        run = runs.get(job_id, {})
        name, about = job_runs.label_for(job_id)
        trigger = job.get("trigger") if job else None
        verdict = job_on_time(trigger, run, now=now, runs_available=runs_available, worker_alive=worker_alive)
        rows.append(
            {
                "id": job_id,
                "name": name,
                "about": about,
                "registered": job is not None,
                # Additive: the app expects this job to be registered now (its switch is on) but it is not.
                "required": job_id in required,
                "required_missing": job_id in required and job is None and snapshot_known,
                "required_problem": required[job_id]
                if job_id in required and job is None and snapshot_known
                else None,
                "schedule": job_runs.describe_schedule(trigger) if trigger else None,
                "next_run": job.get("next_run") if job else None,
                **{f: run.get(f) for f in _RUN_FIELDS},
                # V2-M08-T03: did it start when expected? Additive, read only.
                **verdict,
                # V2-M08-T07 G1: a scheduled nightly brain run that was cut off. Additive, read only.
                "interrupted_text": _interrupted_text(job_id, expected, finished),
            }
        )
    return {
        "generated_at": now.isoformat(),
        "worker_alive": worker_alive,
        "runs_available": runs_available,
        # Additive: ids of required jobs that are not registered, with plain-English reasons.
        "required_jobs_missing": [
            {"id": r["id"], "problem": r["required_problem"]} for r in rows if r["required_missing"]
        ],
        "jobs": rows,
    }


_NO_LABEL = object()  # finished_day could not be read: never guess a label


def _interrupted_text(job_id: str, expected: Any, finished: Any) -> str | None:
    """Only the brain nightly row. The follow-up state is set to "done" in a finally, so a state still at
    "running" while the brain-run lock is free means the process died inside the job. The lock is freed when
    the run commits, before the job's after-run steps, so a finished nightly (`finished`) is never labelled.
    """
    if job_id != nightly_interrupted.JOB or finished is _NO_LABEL:
        return None
    why = nightly_interrupted.current(expected, finished_day=finished, allow_missing=False)
    return nightly_interrupted.text(why, expected) if why else None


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


_FEED_JOBS = ("daily_market_feeds_morning", "daily_market_feeds", "daily_market_feeds_final")
#: The feeds that can be compared row by row. Bulk and block deals cannot: their key is a hash of the content.
_COMPARED_FEEDS = (
    ("delivery", "Closing price and delivery file"),
    ("institutional_flows", "FII and DII money flows"),
    ("upcoming_events", "Results dates and company actions"),
    ("restrictions", "Exchange watch lists"),
)


def _revision_run(job_id: str, run: dict[str, Any]) -> dict[str, Any]:
    stored = run.get("last_counts")
    recorded = isinstance(stored, dict)
    counts = stored if recorded else {}
    # Only known feeds and whole numbers are passed on; a missing feed is None, never 0.
    feeds = [
        {"key": key, "label": label, "count": counts[key] if type(counts.get(key)) is int else None}
        for key, label in _COMPARED_FEEDS
    ]
    checked = [f["count"] for f in feeds if f["count"] is not None]
    total = sum(checked) if checked else None
    summary = None
    if total:
        summary = (
            f"NSE sent a different value for {total} stored feed row(s); "
            "the first stored value was kept (nothing was changed)."
        )
    return {
        "job_id": job_id,
        "name": job_runs.label_for(job_id)[0],
        "finished_at": run.get("last_finished_at"),
        "recorded": recorded,
        "total": total,
        "summary": summary,
        "feeds": feeds,
    }


@router.get("/feed-revisions")
def feed_revisions() -> dict[str, Any]:
    """The latest run of each NSE files job: rows NSE sent a different value for. Older runs are not kept."""
    runs, runs_available = job_runs.read_runs()
    return {
        "runs_available": runs_available,
        "runs": [_revision_run(job_id, runs.get(job_id, {})) for job_id in _FEED_JOBS],
    }


@router.get("/scan")
def scan_summary_status() -> dict[str, Any]:
    """Today's daily scan, for Admin > Jobs: did the scheduled 15:45 job run, and which run (scheduled, retry,
    manual or start-up recovery) produced the current result. Read only; counts and fixed sentences, never
    error text. The record is the latest attempt's, so an older day's record has `is_current` false."""
    now = datetime.now(UTC)
    runs, runs_available = job_runs.read_runs()
    return scan_summary.build(
        heartbeat.read_last_scan(),
        runs,
        runs_available,
        now,
        scan_readiness.target_session(now).isoformat(),
    )
