# ruff: noqa: E501 (long plain-English text)
"""Backup freshness (D27): is the nightly database backup running, and is the off-server copy recent?

Read only. It reads two small files the nightly script (infra/deploy/daily-backup.sh) already keeps in the
backup folder, mounted read-only into the app (BACKUP_STATUS_DIR):

* `daily-last.txt`: "<ok|failed> <UTC time> local=<file> offsite=<ok|not set up|failed|...>", written at the end of
  every run, good or bad. If it is old, the job did not run.
* `offsite-last-ok.txt`: one UTC time, written only when an off-server copy was made and checked. If it is old, the
  off-server copy is overdue.

Nothing here makes a backup, talks to Google Drive or changes a file. The states, worst first:

  unavailable      the folder is set but the record cannot be read (shown, no alert: a mount problem, not a verdict)
  missed           the last record is older than the limit (26 h): the nightly job did not run     -> alert
  failed           the last run reported a failure (the workflow already sends its own message)    -> shown
  offsite_overdue  the last good off-server copy is older than the limit                           -> alert
  local_only       the server copy is fine and no off-server copy has ever been recorded           -> shown
  ok               a recent good run, and (when an off-server copy is in use) a recent off-server copy
  not_configured   BACKUP_STATUS_DIR is not set (local runs): nothing is judged

One alert per condition per day: Redis keeps "already sent today" (a restart cannot repeat it); without Redis the
process remembers. Plain English, no paths, tokens or account data in any message.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger

log = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")
RECORD_FILE = "daily-last.txt"
OFFSITE_FILE = "offsite-last-ok.txt"
ALERT_KEY = "stml:backup_alert:{condition}:{day}"
ALERT_TTL_SECONDS = 36 * 3600
ALERT_CONDITIONS = ("missed", "offsite_overdue")

_RECORD = re.compile(
    r"^(?P<result>ok|failed) (?P<at>\S+) local=(?P<local>.*?) "
    r"offsite=(?P<offsite>ok|not set up|failed|skipped|unknown)(?: (?P<extra>.+))?$"
)

_sent_here: set[tuple[str, str]] = set()
_lock = threading.Lock()


def reset_dedupe() -> None:
    """For tests."""
    with _lock:
        _sent_here.clear()


def _limit_hours() -> int:
    return int(settings.BACKUP_OVERDUE_HOURS)


def _parse_time(text: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _ist(dt: datetime | None) -> str | None:
    return None if dt is None else dt.astimezone(IST).strftime("%d %b %H:%M IST")


def _hours(now: datetime, then: datetime | None) -> float | None:
    if then is None:
        return None
    return round(max((now - then).total_seconds(), 0.0) / 3600, 1)


def read_record(folder: Path) -> dict[str, Any] | None:
    """The parsed `daily-last.txt`, or None when it is missing, empty or not in the expected shape."""
    try:
        text = (folder / RECORD_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    match = _RECORD.match(text.splitlines()[0]) if text else None
    if match is None:
        return None
    at = _parse_time(match["at"])
    if at is None:
        return None
    return {"result": match["result"], "at": at, "offsite": match["offsite"], "extra": match["extra"] or ""}


def read_offsite_ok(folder: Path) -> datetime | None:
    try:
        return _parse_time((folder / OFFSITE_FILE).read_text(encoding="utf-8").strip().splitlines()[0])
    except (OSError, IndexError):
        return None


def evaluate(now: datetime | None = None, folder: str | Path | None = None) -> dict[str, Any]:
    """The backup's freshness as one small dict. Never raises."""
    now = now or datetime.now(UTC)
    limit = _limit_hours()
    base: dict[str, Any] = {
        "status": "not_configured",
        "limit_hours": limit,
        "last_run_at": None,
        "last_run_result": None,
        "last_run_hours_ago": None,
        "offsite_state": None,
        "last_offsite_ok_at": None,
        "last_offsite_ok_hours_ago": None,
        "plain": "Backup freshness is not checked here (no backup folder is set).",
    }
    folder = folder if folder is not None else settings.BACKUP_STATUS_DIR
    if not folder:
        return base
    try:
        path = Path(folder)
        record = read_record(path)
        offsite_ok = read_offsite_ok(path)
    except Exception as exc:  # noqa: BLE001 - a broken read must never break the digest or the job
        log.warning("backup_freshness.read_failed", error_kind=type(exc).__name__)
        record, offsite_ok = None, None
    if record is None:
        return {
            **base,
            "status": "unavailable",
            "plain": "The nightly backup record cannot be read, so backup freshness is unknown.",
        }

    run_age = _hours(now, record["at"])
    off_age = _hours(now, offsite_ok)
    base.update(
        last_run_at=_ist(record["at"]),
        last_run_result=record["result"],
        last_run_hours_ago=run_age,
        offsite_state=record["offsite"],
        last_offsite_ok_at=_ist(offsite_ok),
        last_offsite_ok_hours_ago=off_age,
    )
    if run_age is not None and run_age > limit:
        status, plain = (
            "missed",
            (
                f"The nightly backup has not run: the last record is from {base['last_run_at']} "
                f"({run_age:.0f} hours ago; the limit is {limit})."
            ),
        )
    elif record["result"] == "failed":
        status, plain = (
            "failed",
            (
                f"The last nightly backup ({base['last_run_at']}) reported a failure. "
                "The server copy may be missing; open the Daily backup run."
            ),
        )
    elif offsite_ok is not None and off_age is not None and off_age > limit:
        status, plain = (
            "offsite_overdue",
            (
                f"The last good off-server backup copy is {off_age:.0f} hours old "
                f"(from {base['last_offsite_ok_at']}; the limit is {limit})."
            ),
        )
    elif offsite_ok is None and record["offsite"] != "ok":
        status, plain = (
            "local_only",
            ("The nightly backup is fresh, but no off-server copy has been recorded yet."),
        )
    else:
        status, plain = (
            "ok",
            (
                f"The nightly backup ran {run_age:.0f} hours ago"
                + (f" and the off-server copy is {off_age:.0f} hours old." if off_age is not None else ".")
            ),
        )
    return {**base, "status": status, "plain": plain}


def attention_line(result: dict[str, Any]) -> str | None:
    """The one line the ops digest adds when this needs a look; None when all is well or not judged."""
    if result["status"] in ("missed", "failed", "offsite_overdue", "unavailable"):
        return result["plain"]
    return None


# ------------------------------------------------------------------------------------------------- alert


def _redis_client():
    import redis

    return redis.Redis.from_url(settings.REDIS_URL, socket_timeout=1.0, socket_connect_timeout=1.0)


def _first_today(condition: str, day: str, client_factory: Callable[[], Any]) -> bool:
    """True the first time this condition is seen on this IST day. Redis first (survives a restart), else memory."""
    try:
        return bool(
            client_factory().set(
                ALERT_KEY.format(condition=condition, day=day), "1", nx=True, ex=ALERT_TTL_SECONDS
            )
        )
    except Exception:  # noqa: BLE001 - no Redis: this process remembers instead
        with _lock:
            if (condition, day) in _sent_here:
                return False
            _sent_here.add((condition, day))
            return True


def alert_if_needed(
    now: datetime | None = None,
    result: dict[str, Any] | None = None,
    send: Callable[[str], object] | None = None,
    client_factory: Callable[[], Any] | None = None,
) -> str | None:
    """Send ONE Telegram message for a missed run or an overdue off-server copy, once per condition per IST day.
    Returns the condition alerted, or None (all well, already sent today, or any error). Never raises."""
    try:
        now = now or datetime.now(UTC)
        client_factory = client_factory or _redis_client  # looked up now, so a test can swap it
        result = result or evaluate(now)
        condition = result["status"]
        if condition not in ALERT_CONDITIONS:
            return None
        day = now.astimezone(IST).date().isoformat()
        if not _first_today(condition, day, client_factory):
            return None
        text = (
            "⚠️ " + result["plain"] + " Open GitHub, Actions, 'Daily backup'. The trading app is not affected."
        )
        if send is None:
            from swing_trade_ml.notifications import notifier

            sent = bool(notifier.send_sync(text))
        else:
            sent = bool(send(text))
        if not sent:  # not delivered: let a later run today try again
            try:
                client_factory().delete(ALERT_KEY.format(condition=condition, day=day))
            except Exception:  # noqa: BLE001
                with _lock:
                    _sent_here.discard((condition, day))
            return None
        return condition
    except Exception as exc:  # noqa: BLE001 - an alert must never break the scheduler
        log.warning("backup_freshness.alert_failed", error_kind=type(exc).__name__)
        return None


def window_start(now: datetime) -> datetime:
    """The oldest a good record may be at `now` (for readers that want the cut-off itself)."""
    return now - timedelta(hours=_limit_hours())
