"""`require_capability("<id>")`: a FastAPI dependency that lets a route through only for callers who may use
that capability in the registry (core/capabilities.py, #335).

For scheduled jobs (no person, no plan) use services/capabilities.py::capability_allowed_for_system instead.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import HTTPException, status

from swing_trade_ml.api.deps import SWITCHED_OFF, PlanAccessDep
from swing_trade_ml.core import capabilities as caps
from swing_trade_ml.core.plan_access import PlanAccess


def require_capability(cap_id: str) -> Callable[[PlanAccess], None]:
    """Build the guard. An unknown id raises KeyError here, when the route is declared, never per request."""
    cap = caps.get(cap_id)

    def _guard(access: PlanAccessDep) -> None:
        if access.allows(cap_id):
            return
        if cap_id in access.blocked:
            raise HTTPException(status.HTTP_403_FORBIDDEN, SWITCHED_OFF)
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"“{cap.label}” isn't included in the {access.plan} plan."
        )

    return _guard
