"""Paper Trading Observatory (#284 G12, spec section 8): the stored 100-portfolio paper simulation.

Owner only, the same guard as the Brain Observatory (`require_owner`). Every read goes through the
Observatory's own READ ONLY, time-limited transaction (services/brain_observatory/db.py). The one write
is the owner's review note on a daily observation day.
Simulated paper portfolios only: nothing here touches real money, orders, positions or customer screens.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import require_owner
from swing_trade_ml.db.session import get_db
from swing_trade_ml.services import paper_forward_positions as fp
from swing_trade_ml.services import paper_forward_view as fv
from swing_trade_ml.services import paper_observatory as po
from swing_trade_ml.services import paper_review
from swing_trade_ml.services.brain_observatory.db import get_readonly_db

ReadOnlyDb = Annotated[Session, Depends(get_readonly_db)]
router = APIRouter(
    prefix="/paper/observatory",
    tags=["paper-observatory"],
    dependencies=[Depends(require_owner)],
)


def _or_404(fn, *args):
    try:
        return fn(*args)
    except po.NotFoundError as exc:
        raise HTTPException(404, f"No such {exc.args[0] if exc.args else 'record'} in this run.") from exc


@router.get("/runs")
def runs(db: ReadOnlyDb) -> dict:
    return po.list_runs(db)


@router.get("/runs/{run_id}")
def run_summary(run_id: int, db: ReadOnlyDb) -> dict:
    return _or_404(po.run_summary, db, run_id)


@router.get("/runs/{run_id}/portfolios/{portfolio_id}")
def portfolio(run_id: int, portfolio_id: int, db: ReadOnlyDb) -> dict:
    return _or_404(po.portfolio_detail, db, run_id, portfolio_id)


@router.get("/runs/{run_id}/fills/{fill_id}")
def fill_trace(run_id: int, fill_id: int, db: ReadOnlyDb) -> dict:
    return _or_404(po.fill_trace, db, run_id, fill_id)


class Review(BaseModel):
    status: Literal["not_reviewed", "reviewed", "issue", "follow_up"]
    comment: str = Field("", max_length=2000)
    issue_ref: str = Field("", max_length=128)


@router.get("/forward")
def forward_runs(db: ReadOnlyDb) -> dict:
    return fv.list_forward_runs(db)


@router.get("/forward/{run_key}/today")
def forward_today(run_key: str, db: ReadOnlyDb) -> dict:
    return _or_404(fv.today, db, run_key)


@router.get("/forward/{run_key}/days")
def forward_days(run_key: str, db: ReadOnlyDb) -> dict:
    return _or_404(fv.journal, db, run_key)


@router.get("/forward/{run_key}/days/{session}")
def forward_day(run_key: str, session: date, db: ReadOnlyDb) -> dict:
    return _or_404(fv.journal_day, db, run_key, session)


@router.get("/forward/{run_key}/positions")
def forward_positions(run_key: str, db: ReadOnlyDb) -> dict:
    return _or_404(fp.positions, db, run_key)


@router.get("/forward/{run_key}/positions/{portfolio}/{security_id}")
def forward_position(
    run_key: str, portfolio: str, security_id: int, db: ReadOnlyDb, opened_on: date | None = None
) -> dict:
    return _or_404(fp.position_history, db, run_key, portfolio, security_id, opened_on)


@router.get("/forward/{run_key}/checks")
def forward_checks(run_key: str, db: ReadOnlyDb) -> dict:
    return _or_404(fv.checks, db, run_key)


@router.put("/forward/{run_key}/days/{session}/review")
def forward_review(
    run_key: str, session: date, body: Review, db: Annotated[Session, Depends(get_db)]
) -> dict:
    return _or_404(paper_review.save, db, run_key, session, body.status, body.comment, body.issue_ref)
