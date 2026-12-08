# ruff: noqa: E501  (long plain-English lines)
"""Entitlement matrix (#335): every plan x every plan capability, checked server-side through the real gate
(`api.deps.plan_access_for` + `require_auth`) on each route the capability opens.

Today's grants come from the registry defaults; a plan_capabilities row flips one cell and only that cell; an
admin "off" closes a capability for every caller, the owner included; an override can never turn on something
the deployment layer has off."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from swing_trade_ml.api import deps
from swing_trade_ml.api.deps import Principal, plan_access_for
from swing_trade_ml.core import capabilities as caps
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.plans import PLAN_KEYS
from swing_trade_ml.db.models.capability import CapabilityOverride, PlanCapability
from swing_trade_ml.db.models.session import PlanSettings, User
from swing_trade_ml.services import capabilities as service

BRAIN_SAMPLE = ("/brain/runs/latest", "/brain/why/RELIANCE")
CELLS = [(plan, cap.id) for plan in PLAN_KEYS for cap in caps.plan_capabilities()]


def _paths(cap: caps.Capability) -> list[tuple[str, str, str]]:
    """(method, path, query) the gate can be asked about for this capability."""
    if cap.id == "trademind.view":
        return [("GET", p, "") for p in BRAIN_SAMPLE]
    return [(r.method, r.path, "&".join(f"{k}={v}" for k, v in r.query)) for r in cap.routes]


def _allowed(db, principal: Principal, method: str, path: str, query: str) -> bool:
    access = plan_access_for(db, principal)
    request = Request({"type": "http", "method": method, "path": settings.API_V1_PREFIX + path, "query_string": query.encode(), "headers": []})
    try:
        asyncio.run(deps.require_auth(request, access, principal))
    except HTTPException as exc:
        assert exc.status_code == 403
        return False
    return True


@pytest.fixture()
def plans_on(db_session):
    row = db_session.get(PlanSettings, 1) or PlanSettings(id=1)
    row.enabled = True
    db_session.add(row)
    db_session.flush()


def _member(db, plan: str) -> Principal:
    u = User(username=f"matrix335-{plan}", hashed_password="x", is_active=True, role="member", plan=plan)
    db.add(u)
    db.flush()
    return Principal(user=u)


def _owner(db) -> Principal:
    u = User(username="matrix335-owner", hashed_password="x", is_active=True, role="owner", plan="pro", is_superuser=True)
    db.add(u)
    db.flush()
    return Principal(user=u)


@pytest.mark.parametrize(("plan", "cap_id"), CELLS)
def test_each_cell_follows_the_plans_grant_and_a_plan_row_flips_only_that_cell(db_session, plans_on, plan, cap_id):
    cap = caps.get(cap_id)
    member = _member(db_session, plan)
    expected = cap.plans[plan]
    resolved = service.resolved(db_session, plan_key=plan, unrestricted=False)
    assert resolved[cap_id] == ((True, None) if expected else (False, "not_in_plan"))
    for method, path, query in _paths(cap):
        assert _allowed(db_session, member, method, path, query) is expected, (plan, cap_id, path)

    db_session.add(PlanCapability(plan_key=plan, capability_id=cap_id, allowed=not expected))
    db_session.flush()
    for method, path, query in _paths(cap):
        assert _allowed(db_session, member, method, path, query) is (not expected), (plan, cap_id, path)
    after = service.resolved(db_session, plan_key=plan, unrestricted=False)
    assert {k: v for k, v in after.items() if k != cap_id} == {k: v for k, v in resolved.items() if k != cap_id}


@pytest.mark.parametrize("cap_id", [c.id for c in caps.plan_capabilities() if c.routes or c.id == "trademind.view"])
def test_an_admin_off_closes_a_capability_for_every_plan_and_the_owner(db_session, plans_on, cap_id):
    db_session.add(CapabilityOverride(capability_id=cap_id, state="off"))
    db_session.flush()
    callers = [_owner(db_session)] + [_member(db_session, p) for p in PLAN_KEYS]
    for who in callers:
        for method, path, query in _paths(caps.get(cap_id)):
            assert _allowed(db_session, who, method, path, query) is False, (who, cap_id, path)


def test_the_owner_passes_every_plan_route_while_nothing_is_switched_off(db_session):
    owner = _owner(db_session)
    for cap in caps.plan_capabilities():
        for method, path, query in _paths(cap):
            assert _allowed(db_session, owner, method, path, query), (cap.id, path)


@pytest.mark.parametrize("cap_id", ["account.open_signup", "app.customer_screens"])
def test_no_stored_state_turns_on_a_switch_the_deployment_has_off(db_session, monkeypatch, cap_id):
    monkeypatch.setattr(settings, caps.get(cap_id).env_var, False)
    assert service.capability_allowed_for_system(db_session, cap_id) is False
    with pytest.raises(service.CapabilityError) as exc:
        service.set_override(db_session, cap_id, "on", "try to open", actor=None, actor_label="test")
    assert exc.value.status == 422
    assert service.capability_allowed_for_system(db_session, cap_id) is False


@pytest.mark.parametrize("cap_id", ["models.promotion", "orders.real_holdings"])
def test_protected_switches_refuse_every_admin_write(db_session, cap_id):
    for write in (
        lambda: service.set_override(db_session, cap_id, "off", "try", actor=None, actor_label="test"),
        lambda: service.set_plan_grant(db_session, cap_id, "free", True, "try", actor=None, actor_label="test"),
    ):
        with pytest.raises(service.CapabilityError) as exc:
            write()
        assert exc.value.status == 409
