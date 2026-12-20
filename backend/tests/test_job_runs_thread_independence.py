"""A job's note or failure must reach its own run record whichever thread the finished-job listener runs on.

APScheduler runs the listener on the job's thread only if the job is still running when the callback is
added; a job that has already finished has it run on the scheduler thread. The recorder used to key notes and
failures by thread, so those runs lost their note and a crash showed as OK. These tests make the two threads
differ on purpose (no timing luck): the job runs in thread A through APScheduler's own run_job, the listener
in thread B.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from apscheduler.executors.base import run_job

from swing_trade_ml.workers import job_runs
from swing_trade_ml.workers.job_runs import JobRunRecorder


class FakeRedis:
    def hset(self, key, mapping):
        pass


def _job(job_id, func):
    return SimpleNamespace(id=job_id, func=func, args=(), kwargs={}, misfire_grace_time=None)


def _run_on_other_thread(job, run_time):
    """Run the job through APScheduler's run_job on a thread of its own and return the events it made."""
    out: list = []
    t = threading.Thread(target=lambda: out.extend(run_job(job, "default", [run_time], "test")))
    t.start()
    t.join()
    return out


def _recorder(monkeypatch):
    rec = JobRunRecorder(client_factory=FakeRedis)
    monkeypatch.setattr(job_runs, "recorder", rec)
    return rec


def test_a_note_made_on_the_job_thread_is_kept_when_the_listener_runs_elsewhere(monkeypatch):
    rec = _recorder(monkeypatch)
    run_time = datetime.now(UTC) - timedelta(seconds=1)
    events = _run_on_other_thread(
        _job("backup_models", lambda: job_runs.note_detail("Skipped: nothing")), run_time
    )
    for e in events:
        rec.listener(e)
    snap = rec.snapshot("backup_models")
    assert snap["last_status"] == "ok"
    assert snap["last_note"] == "Skipped: nothing"


def test_a_failure_reported_on_the_job_thread_is_kept_when_the_listener_runs_elsewhere(monkeypatch):
    rec = _recorder(monkeypatch)
    run_time = datetime.now(UTC) - timedelta(seconds=1)
    events = _run_on_other_thread(
        _job("daily_ingest", lambda: job_runs.note_failure(OSError("disk"))), run_time
    )
    for e in events:
        rec.listener(e)
    snap = rec.snapshot("daily_ingest")
    assert snap["last_status"] == "failed"
    assert snap["last_error_kind"] == "OSError"


def test_notes_of_two_jobs_never_cross(monkeypatch):
    rec = _recorder(monkeypatch)
    run_time = datetime.now(UTC) - timedelta(seconds=1)
    a = _run_on_other_thread(_job("job_a", lambda: job_runs.note_detail("note for A")), run_time)
    b = _run_on_other_thread(_job("job_b", lambda: job_runs.note_failure(ValueError("x"))), run_time)
    for e in b + a:  # delivered in the opposite order, on this thread
        rec.listener(e)
    assert rec.snapshot("job_a")["last_note"] == "note for A"
    assert rec.snapshot("job_a")["last_status"] == "ok"
    assert rec.snapshot("job_b")["last_status"] == "failed"
    assert rec.snapshot("job_b")["last_note"] is None


def test_a_note_does_not_leak_into_the_next_run_of_the_same_job(monkeypatch):
    rec = _recorder(monkeypatch)
    first = datetime.now(UTC) - timedelta(seconds=2)
    second = first + timedelta(seconds=1)
    for e in _run_on_other_thread(_job("backup_models", lambda: job_runs.note_detail("Skipped")), first):
        rec.listener(e)
    for e in _run_on_other_thread(_job("backup_models", lambda: None), second):
        rec.listener(e)
    assert rec.snapshot("backup_models")["last_note"] is None
    assert not rec._notes and not rec._reported  # nothing left behind


def test_unfinished_runs_do_not_pile_up_entries(monkeypatch):
    rec = _recorder(monkeypatch)
    clock = {"now": datetime.now(UTC)}
    monkeypatch.setattr(job_runs, "_now", lambda: clock["now"])
    _run_on_other_thread(_job("lost", lambda: job_runs.note_detail("never delivered")), clock["now"])
    assert len(rec._notes) == 1
    clock["now"] += timedelta(hours=25)
    _run_on_other_thread(_job("later", lambda: job_runs.note_detail("fresh")), clock["now"])
    assert len(rec._notes) == 1  # the 25-hour-old entry was dropped


def test_a_note_older_than_an_hour_survives_a_later_insert(monkeypatch):
    # A job can report a failure early and keep running for hours; it must still be there when the job ends.
    rec = _recorder(monkeypatch)
    clock = {"now": datetime.now(UTC)}
    monkeypatch.setattr(job_runs, "_now", lambda: clock["now"])
    _run_on_other_thread(_job("slow", lambda: job_runs.note_failure(OSError("early"))), clock["now"])
    clock["now"] += timedelta(hours=2)
    _run_on_other_thread(_job("other", lambda: job_runs.note_detail("later")), clock["now"])
    assert len(rec._reported) == 1 and len(rec._notes) == 1


def test_a_changed_run_job_frame_warns_once_and_falls_back_to_the_thread(monkeypatch):
    warnings = []
    monkeypatch.setattr(job_runs, "_identity_warned", False)
    monkeypatch.setattr(job_runs.log, "warning", lambda event, **kw: warnings.append(event))

    def stand_in_for_run_job():
        # Found by the lookup, but without the `job` and `run_time` locals it reads.
        return job_runs._run_identity()

    monkeypatch.setattr(job_runs, "_apscheduler_run_job", stand_in_for_run_job)
    first, second = stand_in_for_run_job(), stand_in_for_run_job()
    assert first == second == (threading.get_ident(),)
    assert warnings == ["job_runs.run_identity_unavailable"]  # once, not per call
