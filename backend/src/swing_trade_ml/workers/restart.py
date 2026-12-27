"""What the worker does around a restart (V2-M08-T07 G2 and G3; owner approved 26 Dec 2026 IST).

- Before it stops: no new job starts, and the jobs already running get time to finish, so a deploy does not
  cut one off half way. docker-compose.yml gives the worker container `stop_grace_period` for this; keep that
  longer than FINISH_SECONDS. A job still running after its time is cut off: end_process ends the worker.
- After it starts: the jobs in CATCH_UP run once if their last scheduled start was missed while the worker was
  down. Only jobs that are safe to repeat are listed. The scan and the Brain keep their own, stricter rules
  (jobs.run_daily_scan, jobs.run_followup) and are never re-run from here.

Nothing here may stop the worker from starting or stopping: every failure is logged and passed over.
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta

from apscheduler.schedulers.base import BaseScheduler

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.workers import job_runs

log = get_logger(__name__)

#: How long running jobs may take to finish. The Brain's nightly run takes about six minutes.
FINISH_SECONDS = 480.0
#: In market hours the wait is short: the stop-loss check does not run while the worker is stopping. A restart
#: that frees memory waits this long too, at any hour. Not less: a paper sale is saved in several steps, and a
#: position whose sale is cut off half way is never sold automatically again (services/execution._claim_exit).
FINISH_SECONDS_MARKET_HOURS = 30.0

#: Safe to repeat: each copies or downloads what is missing and skips what is already there.
CATCH_UP = ("backup_models", "company_filings", "sync_mutual_fund_navs")
#: After the start-up scan check (60 s), one at a time.
CATCH_UP_FIRST = timedelta(minutes=2)
CATCH_UP_APART = timedelta(minutes=2)

_short_wait = False


def stop_soon() -> None:
    """For a restart that frees memory (services/server_watch.py): a long wait could get the worker killed."""
    global _short_wait
    _short_wait = True


def finish_seconds(now: datetime) -> float:
    if _short_wait:
        return FINISH_SECONDS_MARKET_HOURS
    local = now.astimezone(IST)
    minutes = local.hour * 60 + local.minute
    in_market = local.weekday() < 5 and 9 * 60 <= minutes < 15 * 60 + 30
    return FINISH_SECONDS_MARKET_HOURS if in_market else FINISH_SECONDS


def _running(scheduler: BaseScheduler) -> list[str]:
    """Job ids being run now, from the executors' own count (APScheduler has no public way to ask)."""
    return sorted(
        {jid for ex in scheduler._executors.values() for jid, n in list(ex._instances.items()) if n > 0}
    )


def finish_running_jobs(scheduler: BaseScheduler, limit: float, poll: float = 0.5) -> list[str]:
    """Start no new job and wait up to `limit` seconds for the running ones. Returns those still running."""
    try:
        scheduler.pause()
        # The scheduler holds this lock while it hands jobs over and counts them as running. Taking it means
        # a hand-over that began before the pause is complete, so its job is seen and waited for.
        with scheduler._jobstores_lock:
            pass
        left = _running(scheduler)
        if left:
            log.info("scheduler.waiting_for_jobs", jobs=left, limit_seconds=limit)
        end = time.monotonic() + limit
        while left and time.monotonic() < end:
            time.sleep(poll)
            left = _running(scheduler)
        if left:
            log.warning("scheduler.jobs_cut_off", jobs=left)
        return left
    except Exception as exc:  # noqa: BLE001 - stopping must go on
        log.warning("scheduler.wait_failed", error_kind=type(exc).__name__)
        return ["unknown"]  # a job may still be running, so the process must not count on ending by itself


def end_process(left: list[str]) -> None:
    """End this process now, cutting off the jobs in `left`.

    Without this the worker stays alive, with no stop-loss check, until those jobs end by themselves: Python
    waits for running job threads before it exits, and process 1 of a container is not ended by the SIGTERM
    uvicorn repeats after its shutdown. A restart to free memory has no time limit from Docker either.
    """
    log.warning("scheduler.process_ended", jobs=left)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def queue_missed_jobs(scheduler: BaseScheduler, now: datetime | None = None) -> list[str]:
    """Bring forward the next run of each CATCH_UP job whose last scheduled start never happened.

    The job keeps its id and schedule, so Admin > Jobs records the run as its own and a second restart does
    not repeat it. Without readable run records nothing is queued: a missed run is not guessed.
    """
    from swing_trade_ml.services.job_overdue import _parse, last_expected_start

    queued: list[str] = []
    try:
        now = now or datetime.now(IST)
        runs, available = job_runs.read_runs()
        if not available:
            log.warning("scheduler.catch_up_unknown")
            return []
        at = now + CATCH_UP_FIRST
        for job_id in CATCH_UP:
            job = scheduler.get_job(job_id)
            if job is None:  # its module is switched off
                continue
            expected = last_expected_start(str(job.trigger), now)
            started = _parse((runs.get(job_id) or {}).get("last_started_at"))
            if expected is None or (started is not None and started >= expected):
                continue
            if job.next_run_time is None or job.next_run_time <= at:  # paused, or due by then anyway
                continue
            job.modify(next_run_time=at)
            queued.append(job_id)
            at += CATCH_UP_APART
        if queued:
            log.info("scheduler.catch_up", jobs=queued)
    except Exception as exc:  # noqa: BLE001 - catching up must never stop the worker from starting
        log.warning("scheduler.catch_up_failed", error_kind=type(exc).__name__)
    return queued
