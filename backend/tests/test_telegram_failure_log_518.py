"""Telegram failure record: safe across processes and restarts (#518), plus the last good send (#517).

Known limits of PR #511 that this closes, without a migration:
1. The worker writes the JSON file while the API reads it. A half-written file read as empty made every
   failure vanish for a moment (and erased the owner's acknowledgements in the #516 banner).
2. Worker and API both write the file, with only a thread lock between them: one could overwrite the
   other's entry.
3. Retries live in a background thread. A worker restart inside the ~2 min window left the entry at
   "retrying" for 24 h, and "retrying" never reaches the owner.
Plus: the admin view (#517) needs the time of the last message that got through.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.notifications import failure_log
from swing_trade_ml.notifications import telegram as tg
from swing_trade_ml.notifications.telegram import TelegramNotifier


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "TELEGRAM_ENABLED", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")


def _record(state=failure_log.GAVE_UP, event="signal"):
    return failure_log.record(state, event=event, status=500, reason="HTTP 500", attempts=3)


# 1. A write cut off halfway never wipes the record ------------------------------------------------


def test_a_write_cut_off_halfway_keeps_the_previous_record(monkeypatch):
    first = _record()
    real_write_text = Path.write_text

    def half_then_fail(self, data, *a, **k):
        real_write_text(self, data[: len(data) // 2], *a, **k)
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(Path, "write_text", half_then_fail)
        _record(event="error")  # this save fails partway; must not damage what was there

    assert [e["id"] for e in failure_log.recent()] == [first]


# 2. Writers in different processes take turns ------------------------------------------------------


def test_record_waits_while_another_process_holds_the_file_lock():
    lock = failure_log._lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("other process")  # what another process's lock looks like on disk

    done = threading.Event()
    worker = threading.Thread(target=lambda: (_record(), done.set()))
    worker.start()
    try:
        assert not done.wait(0.4), "record() wrote while another process held the lock"
    finally:
        lock.unlink()
    assert done.wait(5)
    worker.join()
    assert len(failure_log.recent()) == 1
    assert not lock.exists()  # released after the write


def test_a_lock_left_by_a_crashed_process_is_taken_over():
    lock = failure_log._lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("crashed process")
    old = time.time() - failure_log.LOCK_STALE_AFTER_SECONDS - 5
    os.utime(lock, (old, old))

    started = time.monotonic()
    _record()
    assert time.monotonic() - started < 2
    assert len(failure_log.recent()) == 1


def test_a_lock_that_never_frees_does_not_block_the_alert_path(monkeypatch):
    monkeypatch.setattr(failure_log, "LOCK_WAIT_SECONDS", 0.3)
    lock = failure_log._lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("busy")  # fresh, so not stale

    started = time.monotonic()
    entry_id = _record()  # must return, never raise, even without the lock
    assert time.monotonic() - started < 2
    assert isinstance(entry_id, str) and entry_id


# 3. A retry lost to a worker restart still reaches the owner -------------------------------------


def _record_at(when: datetime, state: str) -> str:
    original = failure_log._now
    failure_log._now = lambda: when
    try:
        return failure_log.record(state, event="signal", status=503, reason="HTTP 503", attempts=1)
    finally:
        failure_log._now = original


def test_a_retry_stuck_after_a_restart_is_shown_as_not_delivered():
    now = datetime.now(UTC)
    stuck = _record_at(now - failure_log.RETRY_STALE_AFTER - timedelta(minutes=1), failure_log.RETRYING)

    (row,) = failure_log.needing_attention(now)
    assert row["id"] == stuck
    assert row["state"] == failure_log.GAVE_UP
    assert row["retry_lost"] is True


def test_a_retry_still_inside_its_window_is_not_shown_yet():
    now = datetime.now(UTC)
    _record_at(now - timedelta(seconds=60), failure_log.RETRYING)
    assert failure_log.needing_attention(now) == []


def test_the_stale_window_outlasts_the_whole_retry_schedule():
    whole_schedule = timedelta(seconds=max(tg.RETRY_AT_SECONDS) + 60)
    assert whole_schedule < failure_log.RETRY_STALE_AFTER


# 4. The last message that got through (#517) ------------------------------------------------------


def _notifier(monkeypatch, status: int) -> TelegramNotifier:
    class FakeClient:
        def __init__(self, *a, **k) -> None: ...
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            return httpx.Response(status, text="x")

    monkeypatch.setattr(tg.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(tg, "_spawn", lambda make: None)
    n = TelegramNotifier()
    n._token, n._chat_id = "123456:SECRET-TOKEN-VALUE", "42"
    monkeypatch.setattr(TelegramNotifier, "enabled", property(lambda self: True))
    return n


def test_no_message_delivered_yet_reads_as_none():
    assert failure_log.last_success() is None


def test_a_delivered_message_records_the_last_success_time(monkeypatch):
    n = _notifier(monkeypatch, 200)
    before = datetime.now(UTC).replace(microsecond=0)
    assert asyncio.run(n.send("stop-loss hit", "signal")) is True

    at = failure_log.last_success()
    assert at is not None and before <= at <= datetime.now(UTC)


def test_a_failed_send_leaves_the_last_success_time_alone(monkeypatch):
    asyncio.run(_notifier(monkeypatch, 200).send("first", "signal"))
    first = failure_log.last_success()
    asyncio.run(_notifier(monkeypatch, 500).send("second", "signal"))
    assert failure_log.last_success() == first


def test_the_success_file_holds_only_a_time(monkeypatch):
    asyncio.run(_notifier(monkeypatch, 200).send("stop-loss hit on SECRETSTOCK", "signal"))
    raw = failure_log._success_path().read_text()
    assert set(json.loads(raw)) == {"at"}
    assert "SECRET" not in raw


# 5. Review of PR #761 (DEV-03): the lock belongs to whoever holds it --------------------------------


def test_a_slow_holder_never_deletes_the_lock_of_the_process_that_took_over():
    taken = threading.Event()
    release = threading.Event()

    def newcomer():
        with failure_log._file_lock():
            taken.set()
            release.wait(5)

    lock = failure_log._lock_path()
    with failure_log._file_lock():  # the slow holder
        old = time.time() - failure_log.LOCK_STALE_AFTER_SECONDS - 5
        os.utime(lock, (old, old))  # it paused past the stale limit
        t = threading.Thread(target=newcomer)
        t.start()
        assert taken.wait(5)  # the newcomer took the stale lock over
    try:
        assert lock.exists(), "the slow holder deleted the newcomer's lock"
    finally:
        release.set()
        t.join(5)
    assert not lock.exists()


def test_a_lock_that_cannot_be_inspected_still_gives_up_after_the_wait(monkeypatch):
    monkeypatch.setattr(failure_log, "LOCK_WAIT_SECONDS", 0.3)
    lock = failure_log._lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("busy")
    real_stat = Path.stat

    def stat_fails_for_the_lock(self, *a, **k):
        if self.name == lock.name:
            raise OSError("cannot read")
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", stat_fails_for_the_lock)
    t = threading.Thread(target=_record, daemon=True)
    t.start()
    t.join(3)
    assert not t.is_alive(), "record() kept spinning past the lock wait"


def test_showing_a_lost_retry_does_not_rewrite_the_stored_entry():
    now = datetime.now(UTC)
    _record_at(now - failure_log.RETRY_STALE_AFTER - timedelta(minutes=1), failure_log.RETRYING)
    assert failure_log.needing_attention(now)[0]["retry_lost"] is True

    (stored,) = json.loads(failure_log._path().read_text())
    assert stored["state"] == failure_log.RETRYING
    assert "retry_lost" not in stored
