"""#516: the owner-only, read-only view of urgent Telegram alerts that did not get through.

The endpoint reads only `failure_log.needing_attention()`. It never shows the token, the chat id, the
message text or the free-text reason, and it never changes the record (the banner's "acknowledge" lives in
the browser).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.session import User
from swing_trade_ml.notifications import failure_log
from swing_trade_ml.services import service_keys

URL = "/api/v1/admin/alert-health"
ROW_FIELDS = {
    "id",
    "state",
    "event",
    "status",
    "attempts",
    "first_failed_at",
    "last_attempt_at",
    "retry_lost",
}
_n = count()


def _as(db, role: str) -> dict[str, str]:
    user = User(
        username=f"alert-{role}-{next(_n)}", hashed_password="x", is_active=True, role=role, plan="free"
    )
    db.add(user)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(user.username, {'uid': user.id, 'tv': 0})}"}


@pytest.fixture()
def record_dir(monkeypatch, tmp_path):
    """Point the failure record at an empty folder of this test's own."""
    monkeypatch.setattr(settings, "MODEL_ARTIFACT_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def no_success_yet(monkeypatch):
    """`failure_log.last_success()` comes with DEV-01's #761. Until it is on main, stand in for "none
    recorded"."""
    monkeypatch.setattr(failure_log, "last_success", lambda: None, raising=False)


def _write(folder, entries) -> None:
    (folder / ".telegram_failures.json").write_text(json.dumps(entries))


def _ago(minutes: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _entry(entry_id: str, state: str, *, minutes_ago: int = 5, **extra) -> dict:
    return {
        "id": entry_id,
        "state": state,
        "event": "error",
        "status": 401,
        "reason": "HTTP 401 Unauthorized: bot123456:SECRET-TOKEN chat 987654321",
        "attempts": 3,
        "first_failed_at": _ago(minutes_ago + 2),
        "last_attempt_at": _ago(minutes_ago),
        **extra,
    }


def test_owner_sees_an_empty_list_when_nothing_failed(client, db_session, record_dir):
    r = client.get(URL, headers=_as(db_session, "owner"))
    assert r.status_code == 200
    assert r.json() == {"needs_attention": [], "recent": [], "last_success_at": None}


def test_owner_sees_gave_up_and_permanent_but_not_retrying(client, db_session, record_dir):
    _write(
        record_dir,
        [
            _entry("a1", failure_log.GAVE_UP),
            _entry("b2", failure_log.PERMANENT, event="order", status=403, attempts=1),
            _entry("c3", failure_log.RETRYING, minutes_ago=1),  # fresh: under the stale-retry limit (#761)
        ],
    )
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert [e["id"] for e in body["needs_attention"]] == ["a1", "b2"]
    second = body["needs_attention"][1]
    assert second["state"] == "permanent"
    assert second["event"] == "order"
    assert second["status"] == 403
    assert second["attempts"] == 1
    assert second["first_failed_at"] and second["last_attempt_at"]


def test_an_old_failure_has_dropped_off(client, db_session, record_dir):
    _write(record_dir, [_entry("old", failure_log.GAVE_UP, minutes_ago=25 * 60)])
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert body["needs_attention"] == [] and body["recent"] == []


def test_no_secret_or_free_text_leaves_the_server(client, db_session, record_dir):
    _write(record_dir, [_entry("a1", failure_log.GAVE_UP, text="Stop loss hit on XYZ", chat_id="987654321")])
    r = client.get(URL, headers=_as(db_session, "owner"))
    row = r.json()["needs_attention"][0]
    assert set(row) == ROW_FIELDS
    assert set(r.json()["recent"][0]) == ROW_FIELDS
    for leak in ("SECRET-TOKEN", "987654321", "Stop loss", "reason"):
        assert leak not in r.text


def test_reading_does_not_change_the_record(client, db_session, record_dir):
    entries = [_entry("a1", failure_log.GAVE_UP)]
    _write(record_dir, entries)
    client.get(URL, headers=_as(db_session, "owner"))
    assert json.loads((record_dir / ".telegram_failures.json").read_text()) == entries


@pytest.mark.parametrize("role", ["member", "tester"])
def test_non_owner_is_refused(client, db_session, record_dir, role):
    assert client.get(URL, headers=_as(db_session, role)).status_code == 403


@pytest.mark.parametrize("scope", ["read_status", "read_ops", "read_all"])
def test_a_service_key_is_refused_whatever_its_scope(client, db_session, record_dir, scope):
    _, raw = service_keys.create_key(db_session, name=f"alert-{scope}", scope=scope, created_by="test")
    assert client.get(URL, headers={"X-API-Key": raw}).status_code == 403


def test_no_credentials_is_refused(client, record_dir):
    assert client.get(URL).status_code == 401


def test_writes_are_not_offered(client, db_session, record_dir):
    for method in ("post", "put", "delete"):
        r = getattr(client, method)(URL, headers=_as(db_session, "owner"))
        assert r.status_code == 405, method


# ---------------------------------------------------------------- #517: last good send and recent failures --


def test_last_success_is_sent_as_a_utc_time(client, db_session, record_dir, monkeypatch):
    at = datetime(2026, 12, 8, 10, 30, tzinfo=UTC)
    monkeypatch.setattr(failure_log, "last_success", lambda: at, raising=False)
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert body["last_success_at"] == "2026-12-08T10:30:00+00:00"


def test_recent_lists_every_failure_of_the_day_newest_first_including_retries(client, db_session, record_dir):
    _write(
        record_dir,
        [
            _entry("old", failure_log.GAVE_UP, minutes_ago=90),
            _entry("now", failure_log.RETRYING, minutes_ago=1),
            _entry("mid", failure_log.PERMANENT, minutes_ago=30),
            _entry("gone", failure_log.GAVE_UP, minutes_ago=25 * 60),
        ],
    )
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert [e["id"] for e in body["recent"]] == ["now", "mid", "old"]
    assert [e["retry_lost"] for e in body["recent"]] == [False, False, False]


def test_a_retry_lost_to_a_restart_is_flagged_in_both_lists(client, db_session, record_dir, monkeypatch):
    stuck = _entry("s1", failure_log.RETRYING, minutes_ago=20)
    _write(record_dir, [stuck])
    # DEV-01's #761 needing_attention() reports a stuck retry as gave up with retry_lost.
    lost = {**stuck, "state": "gave_up", "retry_lost": True}
    monkeypatch.setattr(failure_log, "needing_attention", lambda: [lost])
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert body["needs_attention"][0]["state"] == "gave_up"
    assert body["needs_attention"][0]["retry_lost"] is True
    assert body["recent"][0]["id"] == "s1"
    assert body["recent"][0]["state"] == "gave_up"
    assert body["recent"][0]["retry_lost"] is True
