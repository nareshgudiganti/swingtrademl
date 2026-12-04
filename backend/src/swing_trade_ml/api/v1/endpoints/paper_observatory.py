"""Paper Trading Observatory (#284 G12, spec section 8): the stored 100-portfolio paper simulation.

Owner only, GET only, the same guard as the Brain Observatory (`require_owner`). Every request reads
through the Observatory's own READ ONLY, time-limited transaction (services/brain_observatory/db.py).
Simulated paper portfolios only: nothing here touches real money, orders, positions or customer screens.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from swing_trade_ml.api.deps import require_owner
from swing_trade_ml.services import paper_observatory as po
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
