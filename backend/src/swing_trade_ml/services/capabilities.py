# ruff: noqa: E501  (long plain-English lines)
"""The capability registry's database layers (#335): admin overrides and plan grants, read and changed here.

The registry itself (ids, defaults, resolution order) is core/capabilities.py; the contract is
docs/design/capability-registry-contract.md. Every write here records one audit_log row in the same transaction
(the caller commits), with `before` and `after` in a shape `revert` can put back: null means "no row" (inherit).

Read on every request with the request's own session (two tiny tables), so a change applies at once in every
process and needs no deploy.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core import capabilities as caps
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.core.plans import PLAN_KEYS
from swing_trade_ml.db.models.audit import AuditLog
from swing_trade_ml.db.models.capability import CapabilityOverride, PlanCapability
from swing_trade_ml.db.models.session import SubscriptionPlan, User
from swing_trade_ml.services import audit

ACTIONS = ("capability.override", "capability.plan_map", "capability.revert")


class CapabilityError(Exception):
    """A refused change. `status` is the HTTP answer the admin API gives."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


# ---- reads --------------------------------------------------------------------------------------------------


def overrides(db: Session) -> dict[str, CapabilityOverride]:
    return {row.capability_id: row for row in db.execute(select(CapabilityOverride)).scalars()}


def _plan_rows(db: Session, plan_key: str) -> dict[str, PlanCapability]:
    stmt = select(PlanCapability).where(PlanCapability.plan_key == plan_key)
    return {row.capability_id: row for row in db.execute(stmt).scalars()}


def plan_grants(db: Session, plan_key: str) -> dict[str, tuple[bool, str]]:
    """capability id -> (granted, source) for every plan capability. Source, first found: `plan_map` (a
    plan_capabilities row), `legacy_plan` (the plan the owner saved before #335), `default` (the registry)."""
    rows = _plan_rows(db, plan_key)
    saved = db.get(SubscriptionPlan, plan_key)
    legacy = dict(saved.features or {}) if saved is not None else None
    out: dict[str, tuple[bool, str]] = {}
    for cap in caps.plan_capabilities():
        if cap.id in rows:
            out[cap.id] = (bool(rows[cap.id].allowed), "plan_map")
        elif legacy is not None:
            # A feature added after the plan was saved starts off, as core/plans.py::clean_plan always did.
            out[cap.id] = (bool(legacy.get(cap.legacy_feature, False)), "legacy_plan")
        else:
            out[cap.id] = (bool(cap.plans.get(plan_key, False)), "default")
    return out


def resolved(
    db: Session, *, plan_key: str | None, unrestricted: bool, offs: dict[str, CapabilityOverride] | None = None
) -> dict[str, tuple[bool, caps.Reason | None]]:
    """The full map for one caller: capability id -> (allowed, reason)."""
    offs = overrides(db) if offs is None else offs
    grants = plan_grants(db, plan_key) if plan_key in PLAN_KEYS else {}
    out = {}
    for cap in caps.REGISTRY:
        out[cap.id] = caps.resolve(
            cap,
            deployment=caps.deployment_allows(cap),
            override=offs[cap.id].state if cap.id in offs else None,
            plan_grant=grants.get(cap.id, (False, "default"))[0],
            unrestricted=unrestricted,
        )
    return out


def access_sets(db: Session, *, plan_key: str | None, unrestricted: bool) -> tuple[frozenset[str], frozenset[str]]:
    """(ids this caller may use, ids nobody may use right now) for PlanAccess, reading the overrides once."""
    offs = overrides(db)
    mine = resolved(db, plan_key=plan_key, unrestricted=unrestricted, offs=offs)
    everyone = mine if unrestricted else resolved(db, plan_key=None, unrestricted=True, offs=offs)
    return (
        frozenset(c for c, (ok, _) in mine.items() if ok),
        frozenset(c for c, (ok, _) in everyone.items() if not ok),
    )


def blocked_for_everyone(db: Session) -> frozenset[str]:
    """Capabilities no caller may use right now (deployment off or an admin override), owner included."""
    return frozenset(cap_id for cap_id, (ok, _) in resolved(db, plan_key=None, unrestricted=True).items() if not ok)


def capability_allowed_for_system(db: Session, cap_id: str) -> bool:
    """For scheduled jobs and other callers with no person or plan: layers 1-3 only."""
    cap = caps.get(cap_id)
    row = db.get(CapabilityOverride, cap_id)
    return caps.resolve(
        cap, deployment=caps.deployment_allows(cap), override=row.state if row else None, plan_grant=True, unrestricted=True
    )[0]


def _when(value: datetime | None) -> str | None:
    return value.astimezone(IST).isoformat() if value else None


def admin_entry(db: Session, cap: caps.Capability, offs: dict | None = None) -> dict[str, Any]:
    """One row of GET /admin/capabilities (contract §5.1)."""
    offs = overrides(db) if offs is None else offs
    row = offs.get(cap.id)
    entry: dict[str, Any] = {
        "id": cap.id,
        "label": cap.label,
        "description": cap.description,
        "group": cap.group,
        "module": cap.module,
        "kind": cap.kind,
        "protected": cap.protected,
        "override_supported": cap.override_supported,
        "default": cap.default,
        "env_var": cap.env_var,
        "deployment": {"allowed": caps.deployment_allows(cap), "source": "env" if cap.env_var else "default"},
        "override": (
            {"state": row.state, "reason": row.reason, "by": row.updated_by, "at": _when(row.updated_at)} if row else None
        ),
        "plans": None,
        "routes": [r.label() for r in cap.routes] + list(cap.route_notes),
    }
    if cap.kind == "plan":
        entry["plans"] = {
            key: {"allowed": grant[cap.id][0], "source": grant[cap.id][1]}
            for key, grant in ((k, plan_grants(db, k)) for k in PLAN_KEYS)
        }
    return entry


def admin_list(db: Session) -> dict[str, Any]:
    offs = overrides(db)
    return {"plans": list(PLAN_KEYS), "capabilities": [admin_entry(db, c, offs) for c in caps.REGISTRY]}


# ---- writes (each records one audit row; the caller commits) -----------------------------------------------


def _known(cap_id: str) -> caps.Capability:
    try:
        return caps.get(cap_id)
    except KeyError:
        raise CapabilityError(404, f"No capability called {cap_id!r}.") from None


def _editable(cap: caps.Capability) -> None:
    if cap.protected:
        raise CapabilityError(409, f"“{cap.label}” is protected: it changes only in the server settings, never in Admin.")


def _overridable(cap: caps.Capability) -> None:
    if not cap.override_supported:
        raise CapabilityError(409, f"“{cap.label}” is set on the server, not in Admin.")


def _reason(reason: str | None) -> str:
    text = (reason or "").strip()
    if not 3 <= len(text) <= 200:
        raise CapabilityError(422, "Give a reason of 3 to 200 characters.")
    return text


def _override_state(row: CapabilityOverride | None) -> dict[str, Any]:
    return {"state": row.state if row else None, "reason": row.reason if row else None}


def set_override(db: Session, cap_id: str, state: str, reason: str | None, *, actor: User | None, actor_label: str) -> dict[str, Any]:
    cap = _known(cap_id)
    _editable(cap)
    if state not in ("off", "inherit"):
        raise CapabilityError(422, "The override state is 'off' or 'inherit'.")
    _overridable(cap)
    why = _reason(reason)
    row = db.get(CapabilityOverride, cap_id)
    before = _override_state(row)
    _apply_override(db, cap_id, "off" if state == "off" else None, why, actor_label)
    after = {**_override_state(db.get(CapabilityOverride, cap_id)), "reason": why}
    audit.record(db, "capability.override", actor=actor, actor_label=actor_label, target_type="capability", target_id=cap_id, before=before, after=after)
    return admin_entry(db, cap)


def _apply_override(db: Session, cap_id: str, state: str | None, reason: str | None, actor_label: str) -> None:
    row = db.get(CapabilityOverride, cap_id)
    if state is None:
        if row is not None:
            db.delete(row)
    else:
        if row is None:
            row = CapabilityOverride(capability_id=cap_id)
            db.add(row)
        row.state, row.reason, row.updated_by = state, reason, actor_label[:128]
    db.flush()


def _plan_cap(cap_id: str, plan_key: str) -> caps.Capability:
    cap = _known(cap_id)
    if plan_key not in PLAN_KEYS:
        raise CapabilityError(404, f"No plan called {plan_key!r}.")
    _editable(cap)
    if cap.kind != "plan":
        raise CapabilityError(422, f"“{cap.label}” is one switch for everyone; it has no per-plan setting.")
    return cap


def _grant_state(db: Session, cap_id: str, plan_key: str) -> dict[str, Any]:
    row = db.get(PlanCapability, (plan_key, cap_id))
    if row is not None:
        return {"allowed": bool(row.allowed), "source": "plan_map"}
    return {"allowed": None, "source": plan_grants(db, plan_key)[cap_id][1]}


def set_plan_grant(
    db: Session, cap_id: str, plan_key: str, allowed: bool | None, reason: str | None, *, actor: User | None, actor_label: str
) -> dict[str, Any]:
    """Set a plan's grant (allowed True/False), or remove it with allowed=None (back to the inherited value)."""
    cap = _plan_cap(cap_id, plan_key)
    _change_grant(db, cap_id, plan_key, allowed, _reason(reason), actor=actor, actor_label=actor_label)
    return admin_entry(db, cap)


def _grant_before(db: Session, cap_id: str, plan_key: str) -> dict[str, Any]:
    """The grant state for an audit row's `before`. When inherited it also records `effective`, the access the plan
    really had, so a revert can restore it even if the inherited value moves later. Every writer uses this."""
    state = _grant_state(db, cap_id, plan_key)
    if state["allowed"] is None:
        state["effective"] = plan_grants(db, plan_key)[cap_id][0]
    return state


def _change_grant(
    db: Session, cap_id: str, plan_key: str, allowed: bool | None, why: str, *, actor: User | None, actor_label: str
) -> None:
    """The one write path for a plan grant (admin tab and Plans Manager): the row plus its capability.plan_map audit row."""
    before = _grant_before(db, cap_id, plan_key)
    _apply_grant(db, cap_id, plan_key, allowed, why, actor_label)
    after = {**_grant_state(db, cap_id, plan_key), "reason": why}
    audit.record(db, "capability.plan_map", actor=actor, actor_label=actor_label, target_type="capability", target_id=f"{cap_id}@{plan_key}", before=before, after=after)


def _apply_grant(db: Session, cap_id: str, plan_key: str, allowed: bool | None, reason: str | None, actor_label: str) -> None:
    row = db.get(PlanCapability, (plan_key, cap_id))
    if allowed is None:
        if row is not None:
            db.delete(row)
    else:
        if row is None:
            row = PlanCapability(plan_key=plan_key, capability_id=cap_id)
            db.add(row)
        row.allowed, row.reason, row.updated_by = bool(allowed), reason, actor_label[:128]
    db.flush()


def save_plan_features(db: Session, plan_key: str, features: dict[str, bool], *, actor: User | None, actor_label: str) -> None:
    """The Plans Manager's feature toggles, written as plan grants through the admin tab's own path: each toggle
    whose resolved value changes becomes a plan_capabilities row with one capability.plan_map audit row, so the
    capabilities tab's state and history always show it. Unchanged toggles write nothing. Call it before the
    plan's saved features are overwritten, so "before" is the value people actually had."""
    current = plan_grants(db, plan_key)
    for cap in caps.plan_capabilities():
        wanted = bool(features.get(cap.legacy_feature, False))
        if current[cap.id][0] != wanted:
            _change_grant(db, cap.id, plan_key, wanted, "Plans Manager", actor=actor, actor_label=actor_label)


def revert(db: Session, audit_id: int, reason: str | None, *, actor: User | None, actor_label: str) -> dict[str, Any]:
    """Put back the `before` state of one capability change, as a new audited change."""
    why = _reason(reason)
    row = db.get(AuditLog, audit_id)
    if row is None or row.action not in ACTIONS or row.target_type != "capability":
        raise CapabilityError(404, "That change is not a capability change.")
    target = row.target_id or ""
    cap_id, _, plan_key = target.partition("@")
    cap = _known(cap_id)
    _editable(cap)
    before_now: dict[str, Any]
    if plan_key:
        before_now = _grant_before(db, cap_id, plan_key)
        prior = row.before or {}
        wanted = prior.get("allowed")
        _apply_grant(db, cap_id, plan_key, wanted, why, actor_label)
        if wanted is None and "effective" in prior and plan_grants(db, plan_key)[cap_id][0] != bool(prior["effective"]):
            # The inherited value moved since (Plans Manager also updates the legacy plan): pin the old access.
            _apply_grant(db, cap_id, plan_key, bool(prior["effective"]), why, actor_label)
        after_now = _grant_state(db, cap_id, plan_key)
    else:
        _overridable(cap)
        before_now = _override_state(db.get(CapabilityOverride, cap_id))
        _apply_override(db, cap_id, (row.before or {}).get("state"), (row.before or {}).get("reason"), actor_label)
        after_now = _override_state(db.get(CapabilityOverride, cap_id))
    audit.record(
        db,
        "capability.revert",
        actor=actor,
        actor_label=actor_label,
        target_type="capability",
        target_id=target,
        before=before_now,
        after={**after_now, "reason": why, "reverts": audit_id},
    )
    return admin_entry(db, cap)


def recent_changes(db: Session, limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 200))
    stmt = (
        select(AuditLog)
        .where(AuditLog.action.in_(ACTIONS), AuditLog.target_type == "capability")
        .order_by(AuditLog.id.desc())
        .limit(limit)
    )
    return [
        {
            "id": r.id,
            "ts": _when(r.ts),
            "actor": r.actor_label,
            "action": r.action,
            "target": r.target_id,
            "before": r.before,
            "after": r.after,
        }
        for r in db.execute(stmt).scalars()
    ]
