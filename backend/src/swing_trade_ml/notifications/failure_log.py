"""A small record of urgent Telegram alerts that did not get through (#358).

Kept as a JSON file on the shared model volume, same pattern as workers/heartbeat.py: the worker
sends the alerts but the API serves the ops digest, and they are separate processes. No database
table, so no migration. The file holds only words and numbers (event name, HTTP status, short
reason, counts, times). Never the message text, the token or the chat id.

States:
- retrying  : first attempt failed for a temporary reason, retries are pending.
- gave_up   : retries used up. This is the warning the owner should see.
- permanent : refused for a reason retrying cannot fix (bad token, blocked chat). Shown at once.
- info_failed: a routine (informational, tagged) message that failed (V2-M06-T05 N4). Listed in the Admin
  history only: it is not retried here and never counts as needing attention, so it never raises the banner.
  One row per kind (a repeat updates it and counts the tries), and when the record is full routine rows are
  dropped first, so routine failures can never push an urgent failure out of the record.
A message that gets through on a retry removes its entry, so a recovery is silent.

Safe across processes and restarts (#518), still without a migration:
- every save writes a temporary file and swaps it in, so a reader never sees half a file;
- worker and API take turns through a lock file next to the record. A lock left by a crashed process
  is taken over after LOCK_STALE_AFTER_SECONDS, and an alert never waits more than LOCK_WAIT_SECONDS;
- retries live in a background thread, so a worker restart can strand an entry at "retrying". After
  RETRY_STALE_AFTER it is shown to the owner as not delivered (`retry_lost`).
A second small file keeps only the time of the last message that got through (#517).
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from swing_trade_ml.core.config import settings

RETRYING = "retrying"
GAVE_UP = "gave_up"
PERMANENT = "permanent"
INFO_FAILED = "info_failed"
#: A failure stays visible for a day, then drops off so an old outage does not nag forever.
KEEP_FOR = timedelta(hours=24)
MAX_ENTRIES = 30
#: Longer than the whole retry schedule (last retry about 2 min after the first try) plus slack.
RETRY_STALE_AFTER = timedelta(minutes=5)
LOCK_WAIT_SECONDS = 2.0
LOCK_STALE_AFTER_SECONDS = 10.0

_lock = threading.Lock()


def _path() -> Path:
    return Path(settings.MODEL_ARTIFACT_DIR) / ".telegram_failures.json"


def _lock_path() -> Path:
    return _path().with_name(".telegram_failures.lock")


def _success_path() -> Path:
    return _path().with_name(".telegram_last_success.json")


@contextmanager
def _file_lock() -> Iterator[None]:
    """Take turns with the other process. Never raises and never blocks the alert path for long:
    without the lock after LOCK_WAIT_SECONDS, it goes ahead (a rare lost update beats a lost alert).

    The lock file holds its owner's token, and only that owner deletes it, so a holder that paused past
    the stale limit cannot delete the lock of the process that took over. A stale lock is renamed aside
    before it is deleted, so of two processes taking it over usually only one succeeds. (A taker that
    checked just before another created a fresh lock can still move it aside; the result is the same
    rare lost update the LOCK_WAIT_SECONDS fallback already accepts, never a lost alert.)"""
    lock = _lock_path()
    token = f"{os.getpid()}-{uuid.uuid4().hex}"
    held = False
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    with suppress(OSError):
        lock.parent.mkdir(parents=True, exist_ok=True)
    while time.monotonic() < deadline:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            with suppress(OSError):
                if time.time() - lock.stat().st_mtime > LOCK_STALE_AFTER_SECONDS:
                    aside = lock.with_name(f"{lock.name}.{uuid.uuid4().hex[:8]}.stale")
                    os.rename(lock, aside)  # only one taker wins; the loser's rename fails
                    aside.unlink(missing_ok=True)
                    continue
            time.sleep(0.05)
            continue
        except OSError:
            break
        try:
            os.write(fd, token.encode())
        finally:
            os.close(fd)
        held = True
        break
    try:
        yield
    finally:
        if held:
            with suppress(OSError):
                if lock.read_text() == token:
                    lock.unlink()


def _write_atomic(path: Path, text: str) -> None:
    """Write beside the target, then swap it in, so a reader sees the old file or the new one.
    On Linux (production) a reader holding the old file keeps it. On Windows (local development) the
    swap fails while another process has the file open, and that one update is dropped silently."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(text)
        with open(tmp, "rb+") as fh:  # on disk before the swap, so a power cut cannot empty the record
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except OSError:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def _now() -> datetime:
    return datetime.now(UTC)


def _load() -> list[dict[str, Any]]:
    try:
        data = json.loads(_path().read_text())
        return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []


def _save(entries: list[dict[str, Any]]) -> None:
    with suppress(OSError):  # a record that cannot be written must never break the alert path
        _write_atomic(_path(), json.dumps(_trim(entries)))


def _trim(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep MAX_ENTRIES rows. Oldest routine rows go first; urgent rows only once no routine row is left."""
    extra = len(entries) - MAX_ENTRIES
    if extra <= 0:
        return entries
    routine = [i for i, e in enumerate(entries) if e.get("state") == INFO_FAILED]
    drop = set(routine[:extra])
    kept = [e for i, e in enumerate(entries) if i not in drop]
    return kept[-MAX_ENTRIES:]


def record(
    state: str,
    *,
    event: str,
    status: int | None,
    reason: str,
    attempts: int,
    entry_id: str | None = None,
) -> str:
    """Create or update one entry and return its id."""
    entry_id = entry_id or uuid.uuid4().hex[:12]
    now = _now().isoformat(timespec="seconds")
    with _lock, _file_lock():
        entries = _load()
        row = next((e for e in entries if e.get("id") == entry_id), None)
        if row is None:
            row = {"id": entry_id, "first_failed_at": now}
            entries.append(row)
        row.update(
            state=state,
            event=event,
            status=status,
            reason=reason[:160],
            attempts=attempts,
            last_attempt_at=now,
        )
        _save(entries)
    return entry_id


def record_routine(kind: str, *, status: int | None, reason: str) -> str:
    """A routine message of this kind failed: update its row (one per kind, counting the tries) or add one."""
    moment = _now()
    now = moment.isoformat(timespec="seconds")
    # Read and write under one lock, so two processes never add two rows for one kind.
    with _lock, _file_lock():
        entries = _load()
        row = next((e for e in entries if e.get("state") == INFO_FAILED and e.get("event") == kind), None)
        if row is not None and not _within(row, moment - KEEP_FOR):
            entries.remove(row)  # older than a day: start counting again, so the count is for the last day
            row = None
        if row is None:
            row = {"id": uuid.uuid4().hex[:12], "first_failed_at": now, "attempts": 0}
            entries.append(row)
        else:  # the newest failure moves to the end, so the oldest routine kinds are trimmed first
            entries.remove(row)
            entries.append(row)
        tries = row.get("attempts")
        row.update(
            state=INFO_FAILED,
            event=kind,
            status=status,
            reason=reason[:160],
            attempts=(tries if isinstance(tries, int) else 0) + 1,
            last_attempt_at=now,
        )
        _save(entries)
    return row["id"]


def _within(entry: dict[str, Any], cutoff: datetime) -> bool:
    try:
        return datetime.fromisoformat(entry["last_attempt_at"]) >= cutoff
    except (KeyError, TypeError, ValueError):
        return False


def clear(entry_id: str) -> None:
    with _lock, _file_lock():
        _save([e for e in _load() if e.get("id") != entry_id])


def recent(now: datetime | None = None) -> list[dict[str, Any]]:
    cutoff = (now or _now()) - KEEP_FOR
    out = []
    for e in _load():
        try:
            if datetime.fromisoformat(e["last_attempt_at"]) >= cutoff:
                out.append(e)
        except (KeyError, ValueError):
            continue
    return out


def needing_attention(now: datetime | None = None) -> list[dict[str, Any]]:
    """Entries the owner should see: gave up or permanent. A retry still inside its window is not yet a
    problem; one stuck past RETRY_STALE_AFTER lost its retries to a restart and is shown as gave up."""
    now = now or _now()
    out = []
    for e in recent(now):
        state = e.get("state")
        if state in (GAVE_UP, PERMANENT):
            out.append(e)
        elif state == RETRYING:
            try:
                stuck = datetime.fromisoformat(e["last_attempt_at"]) < now - RETRY_STALE_AFTER
            except (KeyError, ValueError):
                continue
            if stuck:
                out.append({**e, "state": GAVE_UP, "retry_lost": True})
    return out


def mark_success(now: datetime | None = None) -> None:
    """Remember when a message last got through. Only the time is kept."""
    stamp = (now or _now()).isoformat(timespec="seconds")
    with suppress(OSError):  # never break the send path
        _write_atomic(_success_path(), json.dumps({"at": stamp}))


def last_success() -> datetime | None:
    """When a Telegram message last got through, or None if none is recorded yet."""
    try:
        return datetime.fromisoformat(json.loads(_success_path().read_text())["at"])
    except (FileNotFoundError, json.JSONDecodeError, OSError, KeyError, TypeError, ValueError):
        return None
