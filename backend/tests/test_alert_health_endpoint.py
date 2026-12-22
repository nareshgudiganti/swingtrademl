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
    assert r.json() == {"needs_attention": [], "recent": [], "last_success_at": None, "email_failed_24h": 0}


def test_a_failed_routine_message_is_in_the_history_but_not_on_the_banner(client, db_session, record_dir):
    # V2-M06-T05 N4: informational sends that failed are listed for Admin, never raised as urgent.
    _write(record_dir, [_entry("i1", failure_log.INFO_FAILED, event="daily_summary", status=500, attempts=1)])
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert body["needs_attention"] == []
    (row,) = body["recent"]
    assert row["state"] == "info_failed" and row["event"] == "daily_summary" and set(row) == ROW_FIELDS


def _audit(db, action: str, hours_ago: float, target_id: str = "7") -> None:
    from swing_trade_ml.db.models.audit import AuditLog

    db.add(
        AuditLog(
            ts=datetime.now(UTC) - timedelta(hours=hours_ago),
            actor_label="system",
            action=action,
            target_type="user",
            target_id=target_id,
            after={"kind": "verify"},
        )
    )
    db.flush()


def test_failed_emails_of_the_last_day_are_counted(client, db_session, record_dir):
    # V2-M06-T05 N2: a count only. No address, no kind, no message leaves the server.
    _audit(db_session, "auth.email_failed", 1, target_id="n***@example.invalid")
    _audit(db_session, "auth.email_failed", 23)
    _audit(db_session, "auth.email_failed", 25)  # older than a day
    _audit(db_session, "auth.login_failed", 1)  # another action
    r = client.get(URL, headers=_as(db_session, "owner"))
    assert r.json()["email_failed_24h"] == 2
    assert "example.invalid" not in r.text and "verify" not in r.text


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


def test_last_success_is_none_until_a_message_gets_through(client, db_session, record_dir):
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert body["last_success_at"] is None


def test_last_success_is_sent_as_a_utc_time(client, db_session, record_dir):
    failure_log.mark_success(datetime(2026, 12, 8, 10, 30, tzinfo=UTC))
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


def test_a_retry_lost_to_a_restart_is_flagged_in_both_lists(client, db_session, record_dir):
    # Stuck longer than RETRY_STALE_AFTER: needing_attention() (#761) says gave up, with retry_lost.
    _write(record_dir, [_entry("s1", failure_log.RETRYING, minutes_ago=20)])
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    assert body["needs_attention"][0]["state"] == "gave_up"
    assert body["needs_attention"][0]["retry_lost"] is True
    assert body["recent"][0]["id"] == "s1"
    assert body["recent"][0]["state"] == "gave_up"
    assert body["recent"][0]["retry_lost"] is True
    # Reading never rewrites the stored record: it still says retrying.
    stored = json.loads((record_dir / ".telegram_failures.json").read_text())
    assert stored[0]["state"] == failure_log.RETRYING


# ------------------------------------------------------------------ typed response (#517 follow-up)


def _schema(client, name: str) -> dict:
    return client.app.openapi()["components"]["schemas"][name]


def test_the_api_schema_describes_the_answer_field_by_field(client):
    """The OpenAPI document names the answer's shape, so a field change shows in the API snapshot (#767)."""
    ok = client.app.openapi()["paths"][URL]["get"]["responses"]["200"]
    op = ok["content"]["application/json"]["schema"]
    assert op == {"$ref": "#/components/schemas/AlertHealthOut"}
    out = _schema(client, "AlertHealthOut")
    assert set(out["properties"]) == {"needs_attention", "recent", "last_success_at", "email_failed_24h"}
    for key in ("needs_attention", "recent"):
        assert out["properties"][key]["items"] == {"$ref": "#/components/schemas/AlertHealthRow"}
    assert set(_schema(client, "AlertHealthRow")["properties"]) == ROW_FIELDS


def test_a_real_answer_validates_against_the_model(client, db_session, record_dir):
    from swing_trade_ml.api.v1.endpoints.alert_health import AlertHealthOut

    entries = [_entry("a1", failure_log.GAVE_UP), _entry("s1", failure_log.RETRYING, minutes_ago=20)]
    _write(record_dir, entries)
    failure_log.mark_success(datetime(2026, 12, 8, 10, 30, tzinfo=UTC))
    body = client.get(URL, headers=_as(db_session, "owner")).json()
    model = AlertHealthOut.model_validate(body)
    assert model.model_dump(mode="json") == body  # nothing added, dropped or reshaped by the model


def test_a_record_with_missing_fields_still_answers_with_nulls(client, db_session, record_dir):
    """Unchanged behaviour: an odd entry in the record file reads as nulls, never as a server error."""
    _write(record_dir, [{"id": "odd", "state": failure_log.GAVE_UP, "last_attempt_at": _ago(5)}])
    r = client.get(URL, headers=_as(db_session, "owner"))
    assert r.status_code == 200
    row = r.json()["needs_attention"][0]
    assert row["event"] is None and row["status"] is None and row["attempts"] is None
    assert row["retry_lost"] is False


def test_a_damaged_value_reads_as_null_and_the_banner_still_gets_its_rows(client, db_session, record_dir):
    """A value of the wrong type in the record file (a text status, a number id) must not turn the answer
    into a server error: the banner would then hide an urgent failure. The bad value reads as null; the
    rest is intact."""
    _write(
        record_dir,
        [_entry("ok1", failure_log.GAVE_UP), _entry("x", failure_log.PERMANENT, status="network", id=12345)],
    )
    r = client.get(URL, headers=_as(db_session, "owner"))
    assert r.status_code == 200
    rows = r.json()["needs_attention"]
    assert len(rows) == 2
    good, bad = sorted(rows, key=lambda row: row["id"] is None)
    assert good["id"] == "ok1" and good["status"] == 401 and good["state"] == "gave_up"
    assert bad["id"] is None and bad["status"] is None
    assert bad["state"] == "permanent" and bad["event"] == "error" and bad["attempts"] == 3
