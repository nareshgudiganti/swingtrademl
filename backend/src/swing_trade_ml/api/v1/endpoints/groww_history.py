"""Groww holding score history route (#686). Owner only, read only; see services/groww/history.py."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends

from swing_trade_ml.api.deps import DbSession, require_real_account
from swing_trade_ml.api.v1.endpoints.groww import Owner, require_groww_owner
from swing_trade_ml.services.groww import history

router = APIRouter(
    prefix="/groww",
    tags=["groww"],
    dependencies=[Depends(require_real_account), Depends(require_groww_owner)],
)


@router.get("/history/{symbol}")
def holding_history(symbol: str, db: DbSession, principal: Owner) -> dict:
    """How the Brain word and model score changed during the current holding of one stock."""
    user_id = principal.user.id if principal.user is not None else None
    if user_id is None:
        from swing_trade_ml.services.groww import sync as groww_sync

        user_id = groww_sync.owner_user_id(db)
    found = history.build(db, user_id, symbol.strip().upper(), datetime.now(UTC)) if user_id else None
    return found or {"holding": None, "instrument": None, "analysis_available": False, "sessions": []}
