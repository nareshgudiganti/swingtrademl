# ruff: noqa: E501 (long explanatory lines)
"""GET /brain/runs/{run_id}/similar-cases: the 5-day similar-case evidence of a run's ideas (feature 3).

Read only, one call per run (the idea cards of a screen share it). The numbers come from
services/similar_case_evidence.py; counts only, never a chance of success. Open to anyone signed in, like the run itself."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from swing_trade_ml.api.deps import DbSession, Principal, get_principal
from swing_trade_ml.services import similar_case_evidence

router = APIRouter(prefix="/brain", tags=["brain"])


@router.get("/runs/{run_id}/similar-cases")
def run_similar_cases(
    run_id: str, db: DbSession, principal: Annotated[Principal, Depends(get_principal)]
) -> dict:
    from swing_trade_ml.api.v1.endpoints.brain import readable_run

    readable_run(db, principal, run_id)  # 404 for no such run, 403 for a book the reader may not see
    out = similar_case_evidence.for_run(db, run_id)
    if out is None:
        raise HTTPException(404, "No such run.")
    return out
