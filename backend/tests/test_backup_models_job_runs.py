"""#404 / V2-M08-T02 G5: Admin > Jobs must tell a model backup that copied from one that was skipped
(no backup folder set) or crashed. Before this, all three were stored as last_status "ok"."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_SUBMITTED, JobExecutionEvent, JobSubmissionEvent
from apscheduler.schedulers.background import BackgroundScheduler

from swing_trade_ml.api.v1.endpoints import jobs as jobs_endpoint
from swing_trade_ml.core.config import settings
from swing_trade_ml.workers import job_runs, jobs
from swing_trade_ml.workers.job_runs import JobRunRecorder

URL = "/api/v1/admin/jobs"
_REAL_READ = job_runs.read_runs


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, str]] = {}

    def hset(self, key, mapping):
        self.data.setdefault(key, {}).update(mapping)

    def hgetall(self, key):
        return {k.encode(): v.encode() for k, v in self.data.get(key, {}).items()}


# ---------------------------------------------------------------- the recorder's note --


def _run(rec: JobRunRecorder, job_id: str, note: str | None = None) -> dict:
    run = datetime.now(UTC) - timedelta(seconds=1)
    rec.listener(JobSubmissionEvent(EVENT_JOB_SUBMITTED, job_id, "default", [run]))
    if note:
        rec.note_detail(note)
    rec.listener(JobExecutionEvent(EVENT_JOB_EXECUTED, job_id, "default", run))
    return rec.snapshot(job_id)


def test_a_note_from_the_job_is_kept_on_that_run_and_cleared_by_the_next_clean_run():
    rec = JobRunRecorder(client_factory=FakeRedis)
    snap = _run(rec, "backup_models", "Skipped: nothing to do")
    assert snap["last_status"] == "ok"
    assert snap["last_note"] == "Skipped: nothing to do"
    assert _run(rec, "backup_models")["last_note"] is None  # recovery: a plain run clears it


def test_a_note_is_cut_to_a_short_line():
    rec = JobRunRecorder(client_factory=FakeRedis)
    assert len(_run(rec, "backup_models", "x" * 500)["last_note"]) <= job_runs.NOTE_MAX_CHARS


def test_note_detail_never_raises():
    job_runs.note_detail(None)  # type: ignore[arg-type]  # must not raise


# ---------------------------------------------------------------- the real job, on a real scheduler --


@contextmanager
def _slow_session_scope():
    """Stand-in for the database session that takes a moment, as the real one does.

    The recorder matches a job's note or failure to its run by thread. APScheduler runs the finished listener
    on the job's own thread only if the job is still running when it adds its callback; a job that has already
    finished (an instant no-op, as here) has the listener run on the scheduler thread instead, and the note is
    lost. That made these tests fail depending on what ran before them. The short pause keeps the job running
    until the callback is attached.
    """
    time.sleep(0.2)
    yield None


@pytest.fixture()
def recorder(monkeypatch):
    rec = JobRunRecorder(client_factory=FakeRedis)
    monkeypatch.setattr(job_runs, "recorder", rec)
    monkeypatch.setattr(jobs, "session_scope", _slow_session_scope)
    monkeypatch.setattr(jobs.notifier, "send_sync", lambda *a, **k: None)
    return rec


def _run_backup_job(rec: JobRunRecorder) -> dict:
    """Run jobs.job_backup_models once through APScheduler, as the worker does, and return its record."""
    sched = BackgroundScheduler(timezone="UTC")
    rec.attach(sched, start_writer=False)
    before = rec.snapshot("backup_models").get("last_finished_at")
    sched.add_job(
        jobs.job_backup_models,
        "date",
        run_date=datetime.now(UTC) + timedelta(milliseconds=50),
        id="backup_models",
    )
    sched.start()
    try:
        for _ in range(100):
            snap = rec.snapshot("backup_models")
            if snap.get("last_finished_at") and snap.get("last_finished_at") != before:
                return snap
            threading.Event().wait(0.05)
        raise AssertionError("the backup job did not finish")
    finally:
        sched.shutdown(wait=True)


def _copied(*_a, **_k):
    return {"enabled": True, "copied": 1, "already_present": 3, "missing": []}


def test_backup_with_no_folder_set_is_recorded_as_skipped_not_silent(recorder, monkeypatch):
    monkeypatch.setattr(settings, "MODEL_BACKUP_DIR", None)
    snap = _run_backup_job(recorder)
    assert snap["last_status"] == "ok"  # nothing broke; it did not do its work
    assert snap["last_note"] == jobs.BACKUP_SKIPPED_NOTE
    assert "MODEL_BACKUP_DIR" in snap["last_note"]


def test_backup_that_crashes_is_recorded_failed_with_the_error_kind_only(recorder, monkeypatch):
    def boom(_db):
        raise OSError("No space left on device: /secret/path")

    monkeypatch.setattr(jobs, "backup_model_artifacts", boom)
    snap = _run_backup_job(recorder)
    assert snap["last_status"] == "failed"
    assert snap["last_error_kind"] == "OSError"
    assert "secret" not in json.dumps(snap)


def test_backup_that_copies_is_ok_with_no_note(recorder, monkeypatch):
    monkeypatch.setattr(jobs, "backup_model_artifacts", _copied)
    snap = _run_backup_job(recorder)
    assert snap["last_status"] == "ok" and snap["last_error_kind"] is None
    assert snap["last_note"] is None


def test_skipped_then_failed_then_successful_runs_recover(recorder, monkeypatch):
    monkeypatch.setattr(settings, "MODEL_BACKUP_DIR", None)
    assert _run_backup_job(recorder)["last_note"] == jobs.BACKUP_SKIPPED_NOTE

    monkeypatch.setattr(jobs, "backup_model_artifacts", lambda _db: (_ for _ in ()).throw(OSError("disk")))
    failed = _run_backup_job(recorder)
    assert failed["last_status"] == "failed" and failed["last_note"] is None

    monkeypatch.setattr(jobs, "backup_model_artifacts", _copied)
    ok = _run_backup_job(recorder)
    assert ok["last_status"] == "ok" and ok["last_error_kind"] is None and ok["last_note"] is None


# ---------------------------------------------------------------- Admin > Jobs --


@pytest.fixture()
def _backup_scheduled(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(
        jobs_endpoint,
        "list_jobs",
        lambda: [
            {
                "id": "backup_models",
                "name": "job_backup_models",
                "trigger": "cron[day_of_week='mon-fri', hour='16', minute='30']",
                "next_run": None,
            }
        ],
    )
    monkeypatch.setattr(job_runs, "read_runs", lambda: _REAL_READ(lambda: fake))
    monkeypatch.setattr(jobs_endpoint.heartbeat, "is_alive", lambda: True)
    return fake


def _row(client) -> dict:
    body = client.get(URL, headers={"X-API-Key": "test-api-key"}).json()
    return {j["id"]: j for j in body["jobs"]}["backup_models"]


def _store(fake: FakeRedis, record: dict) -> None:
    fake.hset(job_runs.REDIS_KEY, {"backup_models": json.dumps(record)})


def test_jobs_view_shows_no_run_recorded(client, _backup_scheduled):
    row = _row(client)
    assert row["on_time_state"] == "never_ran"
    assert row["last_status"] is None and row["last_note"] is None


def test_jobs_view_shows_the_skip_note(client, _backup_scheduled):
    now = datetime.now(UTC).isoformat()
    _store(
        _backup_scheduled,
        {"last_started_at": now, "last_status": "ok", "last_note": jobs.BACKUP_SKIPPED_NOTE},
    )
    row = _row(client)
    assert row["last_status"] == "ok"
    assert row["last_note"] == jobs.BACKUP_SKIPPED_NOTE


def test_jobs_view_shows_the_failure(client, _backup_scheduled):
    now = datetime.now(UTC).isoformat()
    _store(_backup_scheduled, {"last_started_at": now, "last_status": "failed", "last_error_kind": "OSError"})
    row = _row(client)
    assert row["on_time_state"] == "failed"
    assert row["last_error_kind"] == "OSError" and row["last_note"] is None


def test_records_from_before_this_change_have_no_note(client, _backup_scheduled):
    now = datetime.now(UTC).isoformat()
    _store(_backup_scheduled, {"last_started_at": now, "last_status": "ok"})
    assert _row(client)["last_note"] is None
