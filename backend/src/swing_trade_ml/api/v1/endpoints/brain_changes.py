"""What changed since yesterday (ux11): read only, for the TradeMind idea screens.

Compares today's live nightly brain ideas with the previous trading day's. It never runs the
brain and never writes; see services/brain_changes.py. Gated like the other TradeMind brain
reads (core/plans.py::brain_route_access), and hidden while the brain is switched off.

V2-M02-T03 C1: `from` and `to` compare the stored nightly runs of any two past days instead (owner only,
the safe default until the owner decides on member access); `explain=<symbol>` adds each day's stored
"why" for one stock and the score the ledger held for it at the end of that day. Still read only, and nothing
is recomputed.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from swing_trade_ml.api.deps import DbSession, Principal, get_principal
from swing_trade_ml.api.v1.endpoints.brain import (
    _brain_switched_on,
    _why_stored,
    readable_run,
    require_book_access,
)
from swing_trade_ml.services import brain_changes, brain_score_trail

router = APIRouter(prefix="/brain", tags=["brain"], dependencies=[Depends(_brain_switched_on)])


def _explain_day(db, symbol: str, day: date, book: str) -> dict:
    """One compared day of one stock: its stored "why" and its ledger-backed score point."""
    out = _why_stored(db, symbol, day, book, True)
    # A day without a finished nightly run is not compared, so it shows no score either.
    security_id = out["security_id"] if out["run_id"] is not None else None
    point = brain_score_trail.ledger_point_on(db, security_id, day, book, out["run_id"])
    return {**out, "score_point": point}


@router.get("/changes")
def changes(
    db: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
    run_id: str | None = Query(None, max_length=40),
    book: str = Query("paper", pattern="^(paper|live)$"),
    day_from: date | None = Query(None, alias="from", description="First past day (IST) to compare."),
    day_to: date | None = Query(None, alias="to", description="Second past day (IST), after `from`."),
    explain: str | None = Query(
        None, max_length=40, description="With from/to: add each day's stored 'why' for this stock."
    ),
) -> dict:
    require_book_access(principal, book)
    if day_from is None and day_to is None:
        if explain is not None:
            raise HTTPException(422, "Choose two days (from and to) to explain a stock across them.")
        if run_id is not None:
            readable_run(db, principal, run_id)  # a run of a book the reader may not see: refused
        return brain_changes.changes(db, run_id=run_id, book=book, owner=principal.is_owner)

    if day_from is None or day_to is None:
        raise HTTPException(422, "Give both days (from and to), or neither.")
    if run_id is not None:
        raise HTTPException(422, "Choose either a run or two days, not both.")
    if not principal.is_owner:
        raise HTTPException(403, "Comparing two chosen days is for the owner only.")
    from swing_trade_ml.strategies import brain as brain_strategy

    problem = brain_changes.span_problem(day_from, day_to, brain_strategy.today_ist())
    if problem is not None:
        raise HTTPException(422, problem)
    out = brain_changes.changes_between(db, day_from, day_to, book=book, owner=True)
    if explain is not None:
        symbol = explain.strip().upper()
        out["explain"] = {
            "symbol": symbol,
            "previous": _explain_day(db, symbol, day_from, book),
            "current": _explain_day(db, symbol, day_to, book),
        }
    return out
