"""Beginner-friendly, read-only views. GET only; nothing here writes or trades."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import PRIVATE_AREA, PrincipalDep
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.services import beginner_views, insights
from swing_trade_ml.services.brain_observatory.db import get_readonly_db

ReadOnlyDb = Annotated[Session, Depends(get_readonly_db)]

router = APIRouter(prefix="/beginner", tags=["beginner"])


def _not_for_testers(principal: PrincipalDep) -> None:
    """The bot's own (house) paper book is the owner's: a tester reads only the testing book
    (`deps.book_for`). Members never get here (no plan opens /beginner, so require_auth refuses)."""
    if principal.is_tester:
        raise HTTPException(403, PRIVATE_AREA)


@router.get("/events")
def events(
    db: ReadOnlyDb,
    principal: PrincipalDep,
    symbol: str | None = Query(default=None),
    scope: Literal["watchlist", "held", "all"] = "watchlist",
) -> list[dict]:
    """Results and corporate actions coming up in the next 15 trading days."""
    if symbol:
        symbols: list[str] | None = [symbol.upper()]
    elif scope == "held":
        _not_for_testers(principal)
        symbols = beginner_views.held_symbols(db)
    elif scope == "watchlist":
        symbols = beginner_views.watchlist_symbols(db)
    else:
        symbols = None
    return beginner_views.upcoming_events(db, symbols, datetime.now(IST).date())


@router.get("/evidence")
def evidence(db: ReadOnlyDb, principal: PrincipalDep) -> dict:
    """How the practice-money bot is doing, in plain figures. Brain trial shows a count only."""
    _not_for_testers(principal)
    return beginner_views.evidence_summary(db)


@router.get("/insights")
def insights_route(
    db: ReadOnlyDb,
    principal: PrincipalDep,
    period: Literal["day", "week", "month"] = "month",
) -> dict:
    """oa11: day / week / month results of the practice book and (only for the real-account owner) the
    real book, side by side and never added together, with NIFTY 50 and every-stock benchmarks after
    costs. The brain's sealed trial is never part of these figures."""
    _not_for_testers(principal)
    return insights.build(db, period, datetime.now(IST).date(), with_real=principal.can_see_real_account)


@router.get("/stock/{symbol}")
def stock(symbol: str, db: ReadOnlyDb, principal: PrincipalDep) -> dict:
    """Six plain questions about one stock, from stored data only (the brain is never run)."""
    try:
        return beginner_views.stock_brief(db, symbol, datetime.now(IST).date(), owner=principal.is_owner)
    except LookupError:
        raise HTTPException(404, "Not a stock we follow") from None
