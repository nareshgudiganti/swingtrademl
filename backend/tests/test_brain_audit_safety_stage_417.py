"""#417: safety halt/resume and Brain stage/approval changes each write exactly one audit_log row.
Behaviour of the actions themselves is unchanged (their own tests stay green); halt never fails over audit."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from swing_trade_ml.db.models.audit import AuditLog
from swing_trade_ml.services import audit, system_state
from swing_trade_ml.services.brain_golive import stage
from test_brain_m18_approvals import _pending, fx  # noqa: F401  (fixture reused)

HEADERS = {"X-API-Key": "test-api-key"}


def rows(db, action: str) -> list[AuditLog]:
    return list(db.execute(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id)).scalars())


def count(db) -> int:
    return db.execute(select(func.count()).select_from(AuditLog)).scalar_one()


def test_halt_writes_one_row(db_session, client):
    r = client.post("/api/v1/safety/halt", json={"reason": "gap down", "by": "spoofed"}, headers=HEADERS)
    assert r.status_code == 200 and r.json()["new_entries_enabled"] is False
    (row,) = rows(db_session, "safety.halt")
    assert row.actor_label == "api-key"  # from the credential, not the body's `by`
    assert row.before["new_entries_enabled"] is True
    assert row.after["new_entries_enabled"] is False and row.after["reason"] == "gap down"
    assert row.after["claimed_by"] == "spoofed"


def test_resume_writes_one_row_with_before_after_and_reason(db_session, client):
    client.post("/api/v1/safety/halt", json={"reason": "gap down"}, headers=HEADERS)
    r = client.post("/api/v1/safety/resume", json={"reason": "market calm"}, headers=HEADERS)
    assert r.status_code == 200 and r.json()["new_entries_enabled"] is True
    (row,) = rows(db_session, "safety.resume")
    assert row.before["new_entries_enabled"] is False and row.before["halt_reason"] == "gap down"
    assert row.after["new_entries_enabled"] is True and row.after["reason"] == "market calm"
    assert len(rows(db_session, "safety.halt")) == 1


def test_resume_without_a_reason_still_works(db_session, client):
    assert client.post("/api/v1/safety/resume", json={}, headers=HEADERS).status_code == 200
    (row,) = rows(db_session, "safety.resume")
    assert row.after["reason"] == "(none given)"


def test_halt_still_halts_when_the_audit_row_cannot_be_written(db_session, client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("audit table unavailable")

    monkeypatch.setattr(audit, "record", boom)
    r = client.post("/api/v1/safety/halt", json={"reason": "emergency"}, headers=HEADERS)
    assert r.status_code == 200 and r.json()["new_entries_enabled"] is False
    assert system_state.get_state(db_session).new_entries_enabled is False
    assert rows(db_session, "safety.halt") == []


def test_resume_is_refused_when_the_audit_row_cannot_be_written(db_session, monkeypatch):
    system_state.halt(db_session, "emergency", "t")
    monkeypatch.setattr(audit, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        system_state.resume(db_session, "t", audit_kw={})


def test_stage_change_writes_one_row(db_session, client, monkeypatch):
    monkeypatch.setattr(stage, "finished_brain_ideas", lambda db: 30)
    monkeypatch.setattr(
        stage,
        "trial_gate",
        lambda db: {"word": "pass", "sessions": 15, "finished": 30, "profit": True, "beats_random": True},
    )
    r = client.put(
        "/api/v1/brain/stage", json={"stage": "approval", "reason": "trial passed"}, headers=HEADERS
    )
    assert r.status_code == 200 and r.json()["stage"] == "approval"
    (row,) = rows(db_session, "brain.stage_change")
    assert row.actor_label == "api-key"
    assert row.before == {"stage": "shadow"}
    assert row.after == {"stage": "approval", "reason": "trial passed"}


def test_refused_stage_change_writes_no_row(db_session, client):
    r = client.put("/api/v1/brain/stage", json={"stage": "approval", "reason": "try"}, headers=HEADERS)
    assert r.status_code == 409
    assert rows(db_session, "brain.stage_change") == []


def test_rollback_to_practice_still_happens_when_its_audit_row_fails(db_session, monkeypatch):
    from swing_trade_ml.db.models.brain_golive import BrainStageChange

    db_session.add(BrainStageChange(stage="approval", previous_stage="shadow", changed_by="t", reason="t"))
    db_session.flush()
    monkeypatch.setattr(audit, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    stage.set_stage(db_session, "shadow", by="owner", reason="rollback")
    assert stage.current_stage(db_session) == "shadow"


def test_approve_and_reject_each_write_one_row(fx, client):  # noqa: F811
    a = _pending(fx)
    r = client.post(f"/api/v1/brain/approvals/{a.id}/approve", json={"note": "looks fine"}, headers=HEADERS)
    assert r.status_code == 200
    (row,) = rows(fx.db, "brain.approval_approve")
    assert row.target_id == str(a.id) and row.actor_label == "api-key"
    assert row.before == {"status": "pending"}
    assert row.after["status"] == r.json()["status"] and row.after["reason"] == "looks fine"


def test_reject_writes_one_row(fx, client):  # noqa: F811
    a = _pending(fx)
    r = client.post(f"/api/v1/brain/approvals/{a.id}/reject", json={"reason": "too risky"}, headers=HEADERS)
    assert r.status_code == 200
    (row,) = rows(fx.db, "brain.approval_reject")
    assert row.before == {"status": "pending"}
    assert row.after["status"] == "rejected" and row.after["reason"] == "too risky"


def test_refused_approval_writes_no_row(fx, client):  # noqa: F811
    a = _pending(fx)
    client.post(f"/api/v1/brain/approvals/{a.id}/reject", json={"reason": "no"}, headers=HEADERS)
    before = count(fx.db)
    r = client.post(f"/api/v1/brain/approvals/{a.id}/approve", json={}, headers=HEADERS)
    assert r.status_code == 409 and count(fx.db) == before
