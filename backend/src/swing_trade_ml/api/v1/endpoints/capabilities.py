"""The capability registry's API (#335; contract: docs/design/capability-registry-contract.md).

- GET /me/capabilities: what the caller may use, every registered id, with the first denying layer.
- /admin/capabilities: the owner's view and changes. Reads need the owner; every write also needs the
  always-on second step (X-Admin-Mfa) and records one audit_log row in the same transaction.

Protected capabilities (orders, model promotion) are listed read-only: every write to them answers 409.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from swing_trade_ml.api.admin_step_up import StepUpAlways
from swing_trade_ml.api.deps import (
    DbSession,
    PlanAccessDep,
    PrincipalDep,
    actor_name,
    require_key_scope,
    require_owner,
)
from swing_trade_ml.services import capabilities as service

router = APIRouter(tags=["capabilities"])
admin = APIRouter(prefix="/admin/capabilities", tags=["capabilities"], dependencies=[Depends(require_owner)])


class OverrideIn(BaseModel):
    state: str
    reason: str


class GrantIn(BaseModel):
    allowed: bool
    reason: str


class RevertIn(BaseModel):
    reason: str


class ChangeOut(BaseModel):
    """One audit row (contract §6). `before` and `after` are objects; `after` is never null."""

    id: int
    ts: str | None
    actor: str | None
    action: str
    target: str | None
    before: dict[str, Any] | None
    after: dict[str, Any]


class ChangesOut(BaseModel):
    """Contract §5.6: newest first."""

    changes: list[ChangeOut]


@router.get("/me/capabilities", response_model=dict, dependencies=[Depends(require_key_scope)])
def my_capabilities(access: PlanAccessDep, db: DbSession) -> dict[str, Any]:
    """Read-only. The frontend hides things with it; the API enforces the same rules on every call anyway."""
    resolved = service.resolved(db, plan_key=access.plan, unrestricted=access.unrestricted)
    return {
        "plan": access.plan,
        "unrestricted": access.unrestricted,
        "previewing": access.previewing,
        "capabilities": {cid: {"allowed": ok, "reason": why} for cid, (ok, why) in resolved.items()},
    }


def _write(db, fn, *args, **kwargs) -> dict[str, Any]:
    try:
        out = fn(db, *args, **kwargs)
    except service.CapabilityError as exc:
        # Every refusal is raised before anything is written, so there is nothing to undo.
        raise HTTPException(exc.status, str(exc)) from None
    db.commit()
    return out


@admin.get("", response_model=dict)
def list_capabilities(db: DbSession) -> dict[str, Any]:
    return service.admin_list(db)


@admin.get("/audit", response_model=ChangesOut)
def capability_history(db: DbSession, limit: Annotated[int, Query(ge=1, le=200)] = 50) -> ChangesOut:
    return ChangesOut(changes=[ChangeOut(**row) for row in service.recent_changes(db, limit)])


@admin.put("/{cap_id}/override", response_model=dict, dependencies=[StepUpAlways])
def set_override(cap_id: str, body: OverrideIn, db: DbSession, principal: PrincipalDep) -> dict[str, Any]:
    return _write(
        db,
        service.set_override,
        cap_id,
        body.state,
        body.reason,
        actor=principal.user,
        actor_label=actor_name(principal),
    )


@admin.put("/{cap_id}/plans/{plan_key}", response_model=dict, dependencies=[StepUpAlways])
def set_plan_grant(
    cap_id: str, plan_key: str, body: GrantIn, db: DbSession, principal: PrincipalDep
) -> dict[str, Any]:
    return _write(
        db,
        service.set_plan_grant,
        cap_id,
        plan_key,
        body.allowed,
        body.reason,
        actor=principal.user,
        actor_label=actor_name(principal),
    )


@admin.delete("/{cap_id}/plans/{plan_key}", response_model=dict, dependencies=[StepUpAlways])
def clear_plan_grant(
    cap_id: str, plan_key: str, db: DbSession, principal: PrincipalDep, reason: str = ""
) -> dict[str, Any]:
    """Back to the inherited value (the plan's saved setting, else the registry default)."""
    return _write(
        db,
        service.set_plan_grant,
        cap_id,
        plan_key,
        None,
        reason,
        actor=principal.user,
        actor_label=actor_name(principal),
    )


@admin.post("/revert/{audit_id}", response_model=dict, dependencies=[StepUpAlways])
def revert_change(audit_id: int, body: RevertIn, db: DbSession, principal: PrincipalDep) -> dict[str, Any]:
    return _write(
        db, service.revert, audit_id, body.reason, actor=principal.user, actor_label=actor_name(principal)
    )
