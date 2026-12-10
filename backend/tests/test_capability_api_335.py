# ruff: noqa: E501  (long plain-English lines)
"""The capability registry's API (#335): GET /me/capabilities, the owner's admin endpoints (MFA, audit, revert),
the Plans Manager writing the same plan grants, require_capability, and the system check for jobs."""

from __future__ import annotations

from itertools import count

import pyotp
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from swing_trade_ml.api.capability_gate import require_capability
from swing_trade_ml.core import capabilities as caps
from swing_trade_ml.core.config import settings
from swing_trade_ml.core.plan_access import PlanAccess
from swing_trade_ml.core.security import create_access_token
from swing_trade_ml.db.models.audit import AuditLog
from swing_trade_ml.db.models.capability import CapabilityOverride, PlanCapability
from swing_trade_ml.db.models.session import PlanSettings, User
from swing_trade_ml.services.capabilities import capability_allowed_for_system

API = "/api/v1"
ADMIN = f"{API}/admin/capabilities"
_n = count()


@pytest.fixture()
def plans_on(db_session):
    row = db_session.get(PlanSettings, 1) or PlanSettings(id=1)
    row.enabled = True
    db_session.add(row)
    db_session.flush()


def _person(db, role="member", plan="free"):
    u = User(
        username=f"cap335-{role}-{next(_n)}",
        hashed_password="x",
        is_active=True,
        role=role,
        plan=plan,
        is_superuser=role == "owner",
    )
    db.add(u)
    db.flush()
    return {"Authorization": f"Bearer {create_access_token(u.username, {'uid': u.id})}"}


def _owner_mfa(client, db):
    hdr = _person(db, "owner", "pro")
    secret = client.post(f"{API}/admin/mfa/setup", headers=hdr).json()["secret"]
    r = client.post(f"{API}/admin/mfa/enable", json={"code": pyotp.TOTP(secret).now()}, headers=hdr)
    assert r.status_code == 200, r.text
    return {**hdr, "X-Admin-Mfa": r.json()["step_up_token"]}


def _history(client, owner, **params):
    """GET /admin/capabilities/audit: contract §5.6 envelope {"changes": [...]}, newest first."""
    r = client.get(f"{ADMIN}/audit", headers=owner, params=params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body, dict) and set(body) == {"changes"}, body
    for row in body["changes"]:
        assert set(row) == {"id", "ts", "actor", "action", "target", "before", "after"}, row
    return body["changes"]


def _actions(db, action):
    return list(db.execute(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id)).scalars())


# ---- GET /me/capabilities ----------------------------------------------------------------------------------------


def test_a_free_member_sees_every_capability_with_the_first_denying_layer(client, db_session, plans_on):
    body = client.get(f"{API}/me/capabilities", headers=_person(db_session)).json()
    assert (body["plan"], body["unrestricted"], body["previewing"]) == ("free", False, False)
    got = body["capabilities"]
    assert set(got) == {c.id for c in caps.REGISTRY}
    assert got["picks.view"] == {"allowed": True, "reason": None}
    assert got["picks.sizing"] == {"allowed": False, "reason": "not_in_plan"}
    assert got["account.open_signup"] == {"allowed": False, "reason": "deployment_off"}


def test_the_owner_is_unrestricted_and_can_preview_a_plan(client, db_session, plans_on):
    owner = _person(db_session, "owner", "pro")
    body = client.get(f"{API}/me/capabilities", headers=owner).json()
    assert (body["plan"], body["unrestricted"]) == (None, True)
    assert all(body["capabilities"][c.id]["allowed"] for c in caps.plan_capabilities())
    preview = client.get(f"{API}/me/capabilities", headers={**owner, "X-Preview-Plan": "free"}).json()
    assert (preview["plan"], preview["previewing"]) == ("free", True)
    assert preview["capabilities"]["picks.sizing"]["reason"] == "not_in_plan"


# ---- admin endpoints ---------------------------------------------------------------------------------------------


def test_only_the_owner_reads_the_admin_list(client, db_session):
    assert client.get(ADMIN, headers=_person(db_session)).status_code == 403
    body = client.get(ADMIN, headers=_person(db_session, "owner")).json()
    assert body["plans"] == ["free", "pro"]
    assert {c["id"] for c in body["capabilities"]} == {c.id for c in caps.REGISTRY}


def test_a_write_needs_the_two_step_code(client, db_session):
    owner = _person(db_session, "owner")
    r = client.put(f"{ADMIN}/picks.view/override", json={"state": "off", "reason": "test"}, headers=owner)
    assert r.status_code == 403
    assert db_session.get(CapabilityOverride, "picks.view") is None


def test_switching_a_capability_off_applies_at_once_to_everyone_and_is_audited(client, db_session, plans_on):
    owner = _owner_mfa(client, db_session)
    member = _person(db_session)
    r = client.put(
        f"{ADMIN}/picks.view/override", json={"state": "off", "reason": "data problem"}, headers=owner
    )
    assert r.status_code == 200, r.text
    assert r.json()["override"]["state"] == "off"
    for who in (member, owner):
        got = client.get(f"{API}/me/capabilities", headers=who).json()["capabilities"]["picks.view"]
        assert got == {"allowed": False, "reason": "admin_off"}
        assert client.get(f"{API}/signals/picks", headers=who).json() == {
            "detail": "This part of the app is switched off."
        }
    (row,) = _actions(db_session, "capability.override")
    assert (row.target_type, row.target_id) == ("capability", "picks.view")
    assert row.before == {"state": None, "reason": None}
    assert row.after == {"state": "off", "reason": "data problem"}


def test_revert_puts_the_before_state_back_as_a_new_audited_change(client, db_session):
    owner = _owner_mfa(client, db_session)
    client.put(f"{ADMIN}/picks.view/override", json={"state": "off", "reason": "data problem"}, headers=owner)
    (change,) = _actions(db_session, "capability.override")
    r = client.post(f"{ADMIN}/revert/{change.id}", json={"reason": "fixed"}, headers=owner)
    assert r.status_code == 200, r.text
    assert r.json()["override"] is None
    (rev,) = _actions(db_session, "capability.revert")
    assert rev.after["reverts"] == change.id
    history = _history(client, owner)
    assert [h["action"] for h in history][:2] == ["capability.revert", "capability.override"]


@pytest.mark.parametrize("cap_id", ["models.promotion", "orders.real_holdings"])
def test_a_protected_capability_cannot_be_changed_in_admin(client, db_session, cap_id):
    owner = _owner_mfa(client, db_session)
    r = client.put(f"{ADMIN}/{cap_id}/override", json={"state": "off", "reason": "try"}, headers=owner)
    assert r.status_code == 409
    assert _actions(db_session, "capability.override") == []


def test_bad_requests_are_refused_plainly(client, db_session):
    owner = _owner_mfa(client, db_session)
    assert (
        client.put(
            f"{ADMIN}/nope.nothing/override", json={"state": "off", "reason": "abc"}, headers=owner
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"{ADMIN}/picks.view/override", json={"state": "on", "reason": "abc"}, headers=owner
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"{ADMIN}/picks.view/override", json={"state": "off", "reason": "x"}, headers=owner
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"{ADMIN}/picks.view/plans/gold", json={"allowed": True, "reason": "abc"}, headers=owner
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"{ADMIN}/account.open_signup/plans/free", json={"allowed": True, "reason": "abc"}, headers=owner
        ).status_code
        == 422
    )


def test_a_plan_grant_opens_a_capability_for_that_plan_and_delete_inherits_again(
    client, db_session, plans_on
):
    owner = _owner_mfa(client, db_session)
    member = _person(db_session)
    r = client.put(
        f"{ADMIN}/picks.sizing/plans/free", json={"allowed": True, "reason": "promo week"}, headers=owner
    )
    assert r.status_code == 200, r.text
    assert r.json()["plans"]["free"] == {"allowed": True, "source": "plan_map"}
    assert (
        client.get(f"{API}/me/capabilities", headers=member).json()["capabilities"]["picks.sizing"]["allowed"]
        is True
    )
    assert "sizing" in client.get(f"{API}/me/plan", headers=member).json()["features"]
    r = client.delete(f"{ADMIN}/picks.sizing/plans/free", params={"reason": "promo over"}, headers=owner)
    assert r.status_code == 200, r.text
    assert r.json()["plans"]["free"]["source"] == "default"
    assert (
        client.get(f"{API}/me/capabilities", headers=member).json()["capabilities"]["picks.sizing"]["allowed"]
        is False
    )
    assert [a.target_id for a in _actions(db_session, "capability.plan_map")] == ["picks.sizing@free"] * 2


# ---- the Plans Manager writes the same plan grants (coordinator decision, 2026-12-08) -----------------------------


def test_a_plans_manager_toggle_shows_in_the_admin_list_and_the_audit(client, db_session):
    owner = _owner_mfa(client, db_session)
    plan = next(p for p in client.get(f"{API}/admin/plans", headers=owner).json() if p["key"] == "free")
    body = {"features": {**plan["features"], "sizing": True}, "limits": plan["limits"]}
    r = client.put(f"{API}/admin/plans/free", json=body, headers=owner)
    assert r.status_code == 200, r.text
    row = db_session.get(PlanCapability, ("free", "picks.sizing"))
    assert row is not None and row.allowed is True
    listed = next(
        c for c in client.get(ADMIN, headers=owner).json()["capabilities"] if c["id"] == "picks.sizing"
    )
    assert listed["plans"]["free"] == {"allowed": True, "source": "plan_map"}
    history = _history(client, owner)
    # One capability.plan_map row per toggle that changed; unchanged toggles write nothing.
    assert [(h["action"], h["target"]) for h in history] == [("capability.plan_map", "picks.sizing@free")]
    assert history[0]["before"]["allowed"] is None and history[0]["after"]["allowed"] is True


def test_the_plans_manager_needs_the_same_two_step_code(client, db_session):
    owner = _person(db_session, "owner")
    plan = next(p for p in client.get(f"{API}/admin/plans", headers=owner).json() if p["key"] == "free")
    r = client.put(
        f"{API}/admin/plans/free",
        json={"features": plan["features"], "limits": plan["limits"]},
        headers=owner,
    )
    assert r.status_code == 403


# ---- require_capability and the system check ---------------------------------------------------------------------


def test_require_capability_refuses_with_the_plan_message_or_switched_off():
    guard = require_capability("picks.sizing")
    guard(PlanAccess(unrestricted=False, plan="pro", capabilities=frozenset({"picks.sizing"})))
    with pytest.raises(HTTPException) as no_plan:
        guard(PlanAccess(unrestricted=False, plan="free"))
    assert no_plan.value.status_code == 403 and "isn't included in the free plan" in no_plan.value.detail
    with pytest.raises(HTTPException) as off:
        guard(PlanAccess(unrestricted=True, plan=None, blocked=frozenset({"picks.sizing"})))
    assert off.value.detail == "This part of the app is switched off."


def test_require_capability_with_an_unknown_id_fails_when_the_route_is_built():
    with pytest.raises(KeyError):
        require_capability("nope.nothing")


def test_a_job_honours_an_admin_off_switch(db_session):
    assert capability_allowed_for_system(db_session, "screens.digest") is True
    db_session.add(CapabilityOverride(capability_id="screens.digest", state="off"))
    db_session.flush()
    assert capability_allowed_for_system(db_session, "screens.digest") is False


def test_an_admin_off_closes_open_signup_even_when_the_setting_allows_it(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "ALLOW_SIGNUP", True)
    assert client.get(f"{API}/auth/options").json()["signup_allowed"] is True
    db_session.add(CapabilityOverride(capability_id="account.open_signup", state="off"))
    db_session.flush()
    assert client.get(f"{API}/auth/options").json()["signup_allowed"] is False
    r = client.post(
        f"{API}/auth/register",
        json={"email": "a@example.com", "password": "Long-enough-pw-1", "full_name": "A B"},
    )
    assert r.status_code == 404


def test_a_delete_and_an_inherit_write_keep_their_reason_in_after(client, db_session):
    """Contract §6 (review L2, 2026-12-08): `after` is never null. Inherited state is null INSIDE it."""
    owner = _owner_mfa(client, db_session)
    client.put(f"{ADMIN}/picks.view/override", json={"state": "off", "reason": "data problem"}, headers=owner)
    client.put(
        f"{ADMIN}/picks.view/override", json={"state": "inherit", "reason": "data fixed"}, headers=owner
    )
    client.put(
        f"{ADMIN}/picks.sizing/plans/free", json={"allowed": True, "reason": "promo week"}, headers=owner
    )
    client.delete(f"{ADMIN}/picks.sizing/plans/free", params={"reason": "promo over"}, headers=owner)
    history = {(h["action"], h["after"]["reason"]): h for h in _history(client, owner)}
    inherit = history[("capability.override", "data fixed")]
    assert inherit["after"] == {"state": None, "reason": "data fixed"}
    assert inherit["before"] == {"state": "off", "reason": "data problem"}
    deleted = history[("capability.plan_map", "promo over")]
    assert deleted["after"] == {"allowed": None, "source": "default", "reason": "promo over"}
    assert deleted["before"] == {"allowed": True, "source": "plan_map"}


def test_the_history_limit_is_kept_between_1_and_200(client, db_session):
    owner = _owner_mfa(client, db_session)
    for reason in ("one", "two", "three"):
        client.put(
            f"{ADMIN}/picks.view/override",
            json={"state": "off" if reason != "two" else "inherit", "reason": reason},
            headers=owner,
        )
    assert len(_history(client, owner, limit=2)) == 2
    assert client.get(f"{ADMIN}/audit", headers=owner, params={"limit": 0}).status_code == 422
    assert client.get(f"{ADMIN}/audit", headers=owner, params={"limit": 201}).status_code == 422


# ---- review fixes on #800: a view-limited rule switches off only that view; unsupported overrides are refused -----


def _put_off(client, owner, cap_id):
    r = client.put(
        f"{ADMIN}/{cap_id}/override", json={"state": "off", "reason": "pausing for a test"}, headers=owner
    )
    assert r.status_code == 200, r.text


def test_switching_off_bot_trades_blocks_the_bot_view_but_not_the_testers_own_book(client, db_session):
    owner = _owner_mfa(client, db_session)
    assert client.get(f"{API}/portfolio/trades", params={"book": "tester"}, headers=owner).status_code == 200
    _put_off(client, owner, "results.bot_trades")
    assert client.get(f"{API}/portfolio/trades", params={"book": "bot"}, headers=owner).status_code == 403
    assert client.get(f"{API}/portfolio/trades", params={"book": "tester"}, headers=owner).status_code == 200


@pytest.mark.parametrize("path", ["/portfolio/summary", "/portfolio/positions/detailed"])
def test_switching_off_bot_positions_blocks_the_bot_view_but_not_the_testers_own_book(
    client, db_session, path
):
    owner = _owner_mfa(client, db_session)
    _put_off(client, owner, "results.bot_positions")
    assert client.get(f"{API}{path}", params={"book": "bot"}, headers=owner).status_code == 403
    assert client.get(f"{API}{path}", params={"book": "tester"}, headers=owner).status_code == 200


def test_an_override_on_a_switch_the_server_owns_is_refused_and_nothing_is_saved_or_audited(
    client, db_session
):
    owner = _owner_mfa(client, db_session)
    r = client.put(
        f"{ADMIN}/app.customer_screens/override", json={"state": "off", "reason": "no effect"}, headers=owner
    )
    assert r.status_code == 409 and "set on the server, not in Admin" in r.json()["detail"]
    assert db_session.get(CapabilityOverride, "app.customer_screens") is None
    assert _actions(db_session, "capability.override") == []
    listed = {c["id"]: c for c in client.get(ADMIN, headers=owner).json()["capabilities"]}
    assert listed["app.customer_screens"]["override_supported"] is False
    assert listed["account.open_signup"]["override_supported"] is True
    # account.open_signup keeps working as before
    _put_off(client, owner, "account.open_signup")


def test_reverting_a_plans_manager_edit_of_an_inherited_grant_restores_the_old_access(client, db_session):
    owner = _owner_mfa(client, db_session)
    plan = next(p for p in client.get(f"{API}/admin/plans", headers=owner).json() if p["key"] == "free")
    assert plan["features"]["sizing"] is False  # inherited, no plan_capabilities row yet
    assert db_session.get(PlanCapability, ("free", "picks.sizing")) is None
    body = {"features": {**plan["features"], "sizing": True}, "limits": plan["limits"]}
    assert client.put(f"{API}/admin/plans/free", json=body, headers=owner).status_code == 200
    (change,) = _actions(db_session, "capability.plan_map")
    r = client.post(f"{ADMIN}/revert/{change.id}", json={"reason": "undo it"}, headers=owner)
    assert r.status_code == 200, r.text
    from swing_trade_ml.services.capabilities import plan_grants

    assert plan_grants(db_session, "free")["picks.sizing"][0] is False
    after = next(p for p in client.get(f"{API}/admin/plans", headers=owner).json() if p["key"] == "free")
    assert after["features"]["sizing"] is False


def test_undoing_a_revert_of_an_inherited_grant_still_restores_the_old_access(client, db_session):
    """A revert's own audit row must also record the effective access, or undoing it re-inherits a moved value."""
    from swing_trade_ml.services.capabilities import plan_grants

    owner = _owner_mfa(client, db_session)
    plans = lambda: client.get(f"{API}/admin/plans", headers=owner).json()  # noqa: E731
    free = next(p for p in plans() if p["key"] == "free")
    body = {"features": {**free["features"], "model_lab": False}, "limits": free["limits"]}
    assert client.put(f"{API}/admin/plans/free", json=body, headers=owner).status_code == 200
    url = f"{ADMIN}/models.lab/plans/free"
    assert client.put(url, json={"allowed": True, "reason": "trial"}, headers=owner).status_code == 200
    assert client.delete(url, params={"reason": "trial over"}, headers=owner).status_code == 200
    clear = _actions(db_session, "capability.plan_map")[-1]
    r1 = client.post(f"{ADMIN}/revert/{clear.id}", json={"reason": "oops"}, headers=owner)
    assert r1.status_code == 200, r1.text  # grant is True again
    (r1_row,) = _actions(db_session, "capability.revert")
    # Plans Manager saved unchanged: the legacy plan is rewritten from the grants (model_lab now True), no audit row.
    free = next(p for p in plans() if p["key"] == "free")
    assert free["features"]["model_lab"] is True
    assert client.put(f"{API}/admin/plans/free", json={"features": free["features"], "limits": free["limits"]}, headers=owner).status_code == 200
    r2 = client.post(f"{ADMIN}/revert/{r1_row.id}", json={"reason": "undo the undo"}, headers=owner)
    assert r2.status_code == 200, r2.text
    assert plan_grants(db_session, "free")["models.lab"][0] is False
