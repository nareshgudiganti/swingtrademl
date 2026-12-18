"""V2-M08-T03 slice 1: did each scheduled job start when it was expected to? Read-only, from the run records.

Failure and recovery fixtures: synthetic run records and a fixed clock, no Redis, no scheduler, no database.
"""

from __future__ import annotations

import importlib
from datetime import datetime, timedelta

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import job_overdue
from swing_trade_ml.services.job_overdue import job_on_time

scheduler_module = importlib.import_module("swing_trade_ml.workers.scheduler")

WEEKDAYS_1630 = "cron[day_of_week='mon-fri', hour='16', minute='30']"
EVERY_MINUTE = "interval[0:01:00]"
GRACE = timedelta(minutes=30)


def ist(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    """A time in December 2026, India time. 17 Dec 2026 is a Thursday; 21 Dec a Monday."""
    return datetime(2026, 12, day, hour, minute, second, tzinfo=IST)


def run(started: datetime | None = None, status: str | None = "ok", **extra) -> dict:
    rec = {"last_started_at": started.isoformat() if started else None, "last_status": status}
    rec.update(extra)
    return rec


def judge(trigger, record, now, *, runs_available=True, worker_alive=True):
    return job_on_time(
        trigger, record, now=now, runs_available=runs_available, worker_alive=worker_alive, grace=GRACE
    )


# ---------------------------------------------------------------- timed (cron) jobs --


def test_started_at_its_slot_is_on_time():
    out = judge(WEEKDAYS_1630, run(ist(17, 16, 30, 2)), ist(17, 17, 30))
    assert out["on_time_state"] == "on_time"
    assert out["expected_at"] == ist(17, 16, 30).isoformat()


def test_missed_slot_is_overdue_after_the_grace():
    out = judge(WEEKDAYS_1630, run(ist(16, 16, 30, 1)), ist(17, 17, 30))
    assert out["on_time_state"] == "overdue"
    assert out["on_time_text"] == "Overdue: expected at 16:30 on 17 Dec, no start since 16:30 on 16 Dec."


def test_within_the_grace_the_previous_slot_is_what_counts():
    # 16:45 is inside the 30-minute grace for 16:30, so yesterday's start still answers the question.
    out = judge(WEEKDAYS_1630, run(ist(16, 16, 30, 1)), ist(17, 16, 45))
    assert out["on_time_state"] == "on_time"
    assert out["expected_at"] == ist(16, 16, 30).isoformat()


def test_weekend_is_not_a_gap_for_a_weekday_job():
    out = judge(WEEKDAYS_1630, run(ist(18, 16, 30, 1)), ist(21, 10, 0))  # Fri 16:30 -> Mon 10:00
    assert out["on_time_state"] == "on_time"


def test_recovery_a_late_start_after_the_slot_clears_overdue():
    assert judge(WEEKDAYS_1630, run(ist(16, 16, 30)), ist(17, 17, 10))["on_time_state"] == "overdue"
    assert judge(WEEKDAYS_1630, run(ist(17, 17, 20)), ist(17, 17, 30))["on_time_state"] == "on_time"


def test_failed_run_at_its_slot_is_failed_not_overdue():
    out = judge(WEEKDAYS_1630, run(ist(17, 16, 30, 1), status="failed"), ist(17, 17, 30))
    assert out["on_time_state"] == "failed"


def test_recovery_failed_then_next_slot_ok_is_on_time():
    assert judge(WEEKDAYS_1630, run(ist(16, 16, 30), "failed"), ist(16, 17, 30))["on_time_state"] == "failed"
    assert judge(WEEKDAYS_1630, run(ist(17, 16, 30), "ok"), ist(17, 17, 30))["on_time_state"] == "on_time"


def test_overdue_mentions_a_start_the_scheduler_dropped():
    record = run(ist(16, 16, 30), last_missed_at=ist(17, 16, 30).isoformat())
    out = judge(WEEKDAYS_1630, record, ist(17, 17, 30))
    assert out["on_time_state"] == "overdue"
    assert "The scheduler dropped the 16:30 start on 17 Dec" in out["on_time_text"]


def test_no_record_at_all_is_never_ran_not_on_time():
    out = judge(WEEKDAYS_1630, {}, ist(17, 17, 30))
    assert out["on_time_state"] == "never_ran"
    assert out["on_time_text"] == "No run recorded yet; it was expected at 16:30 on 17 Dec."


def test_running_now_wins():
    out = judge(
        WEEKDAYS_1630, run(ist(16, 16, 30), running_since=ist(17, 16, 30).isoformat()), ist(17, 17, 30)
    )
    assert out["on_time_state"] == "running"


# ---------------------------------------------------------------- interval jobs --


def test_interval_job_recent_start_is_on_time():
    out = judge(EVERY_MINUTE, run(ist(17, 12, 0)), ist(17, 12, 1, 30))
    assert out["on_time_state"] == "on_time"


def test_interval_job_stalled_past_two_intervals_is_overdue():
    out = judge(EVERY_MINUTE, run(ist(17, 11, 50)), ist(17, 12, 0))
    assert out["on_time_state"] == "overdue"
    assert out["on_time_text"] == "Overdue: runs every minute, no start since 11:50 on 17 Dec."


def test_interval_with_days_parses():
    out = judge("interval[1 day, 0:00:00]", run(ist(16, 12, 0)), ist(17, 13, 0))
    assert out["on_time_state"] == "on_time"
    assert (
        judge("interval[1 day, 0:00:00]", run(ist(14, 12, 0)), ist(17, 13, 0))["on_time_state"] == "overdue"
    )


# ---------------------------------------------------------------- one-off (date) jobs --

ONE_OFF = "date[2026-12-17 15:39:56 IST]"  # e.g. scan_recovery, queued once at worker start


def test_one_off_job_not_yet_due():
    out = judge(ONE_OFF, {}, ist(17, 15, 40))
    assert out["on_time_state"] == "not_due"
    assert out["on_time_text"] == "Runs once at 15:39 on 17 Dec; not due yet."


def test_one_off_job_with_no_run_after_the_grace_is_never_ran():
    out = judge(ONE_OFF, {}, ist(17, 16, 30))
    assert out["on_time_state"] == "never_ran"


def test_one_off_job_started_is_on_time():
    out = judge(ONE_OFF, run(ist(17, 15, 40)), ist(17, 16, 30))
    assert out["on_time_state"] == "on_time"


def test_one_off_job_utc_text_parses():
    out = judge("date[2026-12-17 10:09:56 UTC]", run(ist(17, 15, 40)), ist(17, 16, 30))
    assert out["on_time_state"] == "on_time"


# ---------------------------------------------------------------- unknown, never guessed --


def test_unreadable_run_records_are_unknown():
    out = judge(WEEKDAYS_1630, run(ist(17, 16, 30)), ist(17, 17, 30), runs_available=False)
    assert out["on_time_state"] == "unknown"
    assert out["on_time_text"] == "Unknown: the run records could not be read."


def test_dead_worker_is_unknown():
    out = judge(WEEKDAYS_1630, run(ist(17, 16, 30)), ist(17, 17, 30), worker_alive=False)
    assert out["on_time_state"] == "unknown"
    assert out["on_time_text"] == "Unknown: the worker is not running, so no job can start."


def test_job_not_in_the_schedule_is_unknown():
    out = judge(None, run(ist(17, 16, 30)), ist(17, 17, 30))
    assert out["on_time_state"] == "unknown"
    assert out["on_time_text"] == "Not in the current schedule."


@pytest.mark.parametrize("trigger", ["date[not a date]", "cron[nonsense='x']", "weird"])
def test_unreadable_schedule_is_unknown(trigger):
    out = judge(trigger, run(ist(17, 16, 30)), ist(17, 17, 30))
    assert out["on_time_state"] == "unknown"
    assert out["expected_at"] is None


def test_bad_start_time_in_the_record_is_unknown():
    out = judge(WEEKDAYS_1630, {"last_started_at": "not a time", "last_status": "ok"}, ist(17, 17, 30))
    assert out["on_time_state"] == "unknown"


# ---------------------------------------------------------------- the real schedule --


def test_every_real_schedule_is_readable_and_timed_jobs_are_ist(monkeypatch):
    monkeypatch.setattr(scheduler_module.settings, "BRAIN_ENABLED", True)
    monkeypatch.setattr(scheduler_module.settings, "ENABLE_SCHEDULER", True)
    monkeypatch.setattr(scheduler_module.job_runs, "attach", lambda s: None)
    fresh = BackgroundScheduler(timezone="UTC")
    real_start = fresh.start
    monkeypatch.setattr(fresh, "start", lambda *a, **k: real_start(paused=True))
    monkeypatch.setattr(scheduler_module, "scheduler", fresh)
    scheduler_module.start_scheduler()
    try:
        jobs = fresh.get_jobs()
        assert jobs
        for job in jobs:
            if isinstance(job.trigger, CronTrigger):
                assert str(job.trigger.timezone) == "Asia/Kolkata", f"{job.id} is not on India time"
            assert job_overdue.last_expected_start(str(job.trigger), ist(17, 17, 30)) is not None, (
                f"{job.id}: schedule {job.trigger} cannot be read"
            )
    finally:
        fresh.shutdown(wait=False)
