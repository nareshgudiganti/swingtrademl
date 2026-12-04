"""Per-run data manifest (Service 1 gaps #5 / #8 lite)."""

from __future__ import annotations

from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.connectors import connector_status
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.modules.m02_perception.snapshot import feature_set_version
from swing_trade_ml.brain.score_evidence import scoring_model_record
from swing_trade_ml.db.models.market import WatchlistSnapshot
from swing_trade_ml.services.watchlist_snapshots import watchlist_as_of

IST = ZoneInfo("Asia/Kolkata")


def _universe_snapshot_date(db: Session, request: c.RunRequest) -> str | None:
    as_of_day = request.as_of.astimezone(IST).date()
    if request.live:
        row = db.execute(select(func.max(WatchlistSnapshot.snapshot_date))).scalar_one_or_none()
        return row.isoformat() if row else None
    row = db.execute(
        select(func.max(WatchlistSnapshot.snapshot_date)).where(WatchlistSnapshot.snapshot_date <= as_of_day)
    ).scalar_one_or_none()
    return row.isoformat() if row else None


def build_data_manifest(db: Session, request: c.RunRequest, ctx: BrainContext) -> dict:
    as_of_day = request.as_of.astimezone(IST).date()
    universe = tuple(ctx.request.universe)
    snap_symbols = watchlist_as_of(db, as_of_day) if not request.live else ()
    return {
        "feature_set_version": feature_set_version(),
        "universe_snapshot_date": _universe_snapshot_date(db, request),
        "universe_count": len(universe),
        "universe_snapshot_symbol_count": len(snap_symbols),
        "live": request.live,
        "as_of": as_of_day.isoformat(),
        "connectors": connector_status(db, as_of_day),
        # Which model produced this run's model scores (issue #377), so a stored card keeps quoting that
        # model's evidence after another one is activated. None when the run scored nothing.
        "score_model": scoring_model_record(ctx.reader),
        # The decision numbers in force (#261 S1): M08 decides with DEFAULT_POLICY plus the two gate settings.
        "policy": _policy_record(),
    }


def _policy_record() -> dict | None:
    """A display record never fails a run (like scoring_model_record): anything that goes wrong is stored as
    None, which later shows as "not recorded"."""
    try:
        from swing_trade_ml.brain import evidence
        from swing_trade_ml.brain.modules.m08_decide.policy import DEFAULT_POLICY
        from swing_trade_ml.core.config import settings

        return evidence.policy_record(
            DEFAULT_POLICY,
            sector_gate_top_n=settings.BRAIN_SECTOR_GATE_TOP_N,
            playbook_gate=settings.BRAIN_PLAYBOOK_GATE,
        )
    except Exception:  # noqa: BLE001
        return None
