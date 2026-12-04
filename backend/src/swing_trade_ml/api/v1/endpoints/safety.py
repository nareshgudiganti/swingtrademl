"""The kill switch, and the log of entries the risk layer refused.

Protected, unlike /system's health probes: anyone who can halt the bot can
stop it trading, and anyone who can read risk events can read the book's
sector exposure from them.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from swing_trade_ml.api.deps import DbSession, PrincipalDep, actor_name
from swing_trade_ml.db.models.safety import RiskEvent
from swing_trade_ml.schemas import (
    DisableExitsRequest,
    EnableExitsRequest,
    HaltRequest,
    ResumeRequest,
    RiskEventOut,
    SystemStateOut,
)
from swing_trade_ml.services import system_state

router = APIRouter(prefix="/safety", tags=["safety"])


def _audit_kw(principal: PrincipalDep, request: Request) -> dict:
    """Who pressed it comes from the credential, never from the `by` label in the body (#417)."""
    return {"actor": principal.user, "actor_label": actor_name(principal), "request": request}


@router.get("/state", response_model=SystemStateOut)
def get_state(db: DbSession) -> SystemStateOut:
    return SystemStateOut.model_validate(system_state.get_state(db))


@router.post("/halt", response_model=SystemStateOut)
def halt(payload: HaltRequest, db: DbSession, principal: PrincipalDep, request: Request) -> SystemStateOut:
    """Stop all new entries immediately. Exits keep running — this can never
    trap capital in a position heading for its stop."""
    return SystemStateOut.model_validate(
        system_state.halt(db, payload.reason, payload.by, audit_kw=_audit_kw(principal, request))
    )


@router.post("/resume", response_model=SystemStateOut)
def resume(
    payload: ResumeRequest, db: DbSession, principal: PrincipalDep, request: Request
) -> SystemStateOut:
    return SystemStateOut.model_validate(
        system_state.resume(db, payload.by, reason=payload.reason, audit_kw=_audit_kw(principal, request))
    )


@router.post("/exits/disable", response_model=SystemStateOut)
def disable_exits(payload: DisableExitsRequest, db: DbSession) -> SystemStateOut:
    """Stop the exit sweep. This is the dangerous switch: open positions stop
    being watched, so no stop-loss, target or time stop fires until exits are
    turned back on — a falling position can lose far more than its stop
    allowed for. It is therefore the one call here that refuses to run
    without a reason. No confirmation step: the caller decides how to ask.

    Entries are untouched — the two switches are independent, and neither
    implies the other.
    """
    return SystemStateOut.model_validate(system_state.disable_exits(db, payload.reason, payload.by))


@router.post("/exits/enable", response_model=SystemStateOut)
def enable_exits(payload: EnableExitsRequest, db: DbSession) -> SystemStateOut:
    """Put open positions back under their stops. Never gated on a reason —
    restoring protection must always be the easier of the two directions."""
    return SystemStateOut.model_validate(system_state.enable_exits(db, payload.by))


@router.get("/risk-events", response_model=list[RiskEventOut])
def risk_events(db: DbSession, limit: int = Query(50, ge=1, le=500)) -> list[RiskEvent]:
    """Newest first — the interesting question is always "what got blocked
    today", not "what got blocked when this started running"."""
    return list(
        db.execute(select(RiskEvent).order_by(RiskEvent.ts.desc(), RiskEvent.id.desc()).limit(limit))
        .scalars()
        .all()
    )
