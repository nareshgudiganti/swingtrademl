# ruff: noqa: E501 (long explanatory lines)
"""Market and sector context for one stock's profile (#390, INT-03 item 5). Read only.

Both blocks come from what the latest finished brain run already stored: the run's banner (mode and reason; the
inputs through `services.market_context`, the one record every screen reads) and its stored M11 sector table
(`brain_runs.context["sectors"]`). Nothing is recomputed per stock. The run is the newest live finished run at or
before the read time, so the answer is as of that run (no look-ahead). A thing the run does not have is an explicit
status ("no_run", "no_sector", "not_ranked"), never a zero or an omitted block. No account figures.
Anyone but the owner is answered from paper-book runs only, the book the Brain routes open to them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from swing_trade_ml.core.config import settings
from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.market_session import IST
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.services import market_context, public_verdict

log = get_logger(__name__)

#: "Top sectors" when the sector gate is off (gate off = 0): the owner's 9 Oct "top 5 sectors" decision.
DEFAULT_TOP_SECTORS = 5
NO_SECTOR_NOTE = "This stock has no sector in the brain's sector map, so it has no sector strength rank."
NOT_RANKED_NOTE = (
    "The latest run has no strength rank for this sector (too little history, or the sector module was off)."
)


def _latest_run(
    db: Session, now: datetime, *, owner: bool, known_by: datetime | None = None, book: str | None = None
) -> BrainRun | None:
    """`known_by` / `book` (V2-M02-T02 E2, optional): a historical view reads only a nightly run of that book that had
    FINISHED by then. None: today's behaviour."""
    query = select(BrainRun).where(BrainRun.status == "done", BrainRun.live.is_(True), BrainRun.as_of <= now)
    if known_by is not None:
        query = query.where(BrainRun.finished_at.is_not(None), BrainRun.finished_at <= known_by)
        if book is not None:
            # A run now "superseded" was still current at `known_by` unless a newer full run had finished by then:
            # the same rule E1/A2 use for brain_history, so both blocks name the same run.
            from swing_trade_ml.services.identity.intelligence_reads import _not_yet_superseded

            query = select(BrainRun).where(
                BrainRun.status.in_(("done", "superseded")),
                BrainRun.live.is_(True),
                BrainRun.as_of <= now,
                BrainRun.finished_at.is_not(None),
                BrainRun.finished_at <= known_by,
                _not_yet_superseded(known_by),
            )
    if book is not None:
        query = query.where(BrainRun.book == book, BrainRun.kind == "nightly")
    elif not owner:  # no book asked: the paper book, whichever kind of run is its newest
        query = query.where(BrainRun.book == "paper")
    return db.execute(
        query.order_by(BrainRun.as_of.desc(), BrainRun.started_at.desc()).limit(1)
    ).scalar_one_or_none()


def _run_date(run: BrainRun) -> str:
    return run.as_of.astimezone(IST).date().isoformat()


def _market(db: Session, run: BrainRun, owner: bool) -> dict[str, Any]:
    reason = run.banner_headline
    if not owner and public_verdict.is_owner_pause(reason):
        reason = public_verdict.PUBLIC_PAUSE_LINE  # the owner's typed pause text is the owner's
    out: dict[str, Any] = {
        "status": "available",
        "run_id": run.id,
        "run_date": _run_date(run),
        "mode": run.banner_mode,
        "reason": reason,
    }
    try:
        with db.begin_nested():
            rec = market_context.market_context(db, run)
    except Exception as exc:  # noqa: BLE001 - the inputs are extra; the stored mode and reason still stand
        log.warning("stock_profile_context.inputs_unavailable", error_kind=type(exc).__name__)
        return {**out, "inputs_status": "unavailable", "inputs": None}
    return {
        **out,
        "inputs_status": "available",
        "run_at_ist": rec["run_at_ist"],
        "label": rec["label"],
        "reconstructed": rec["reconstructed"],
        "inputs": rec["inputs"],
        "missing": rec["missing"],
        "not_available": rec["not_available"],
        "feeds": rec["feeds"],
    }


def _sector(run: BrainRun, symbol: str | None) -> dict[str, Any]:
    from swing_trade_ml.brain.modules.m11_sector.module import sector_index_of

    top_n = settings.BRAIN_SECTOR_GATE_TOP_N
    out: dict[str, Any] = {
        "status": "no_sector",
        "sector": None,
        "name": None,
        "rank": None,
        "of_total": None,
        "rotation": None,
        "strength_20d": None,
        "top_n": top_n if top_n > 0 else DEFAULT_TOP_SECTORS,
        "gate_on": top_n > 0,
        "in_top_sectors": None,
        "run_id": run.id,
        "run_date": _run_date(run),
        "note": NO_SECTOR_NOTE,
    }
    index = sector_index_of(symbol) if symbol else None
    if index is None:
        return out
    row = next((s for s in (run.context or {}).get("sectors", []) if s.get("sector") == index), None)
    if row is None:
        return {**out, "status": "not_ranked", "sector": index, "note": NOT_RANKED_NOTE}
    return {
        **out,
        "status": "ranked",
        "sector": index,
        "name": row.get("name"),
        "rank": row["rank"],
        "of_total": row.get("of_total"),
        "rotation": row.get("rotation"),
        "strength_20d": row.get("strength_20d"),
        "in_top_sectors": row["rank"] <= out["top_n"],
        "note": None,
    }


def sectors_for(
    db: Session, symbols: list[str | None], *, now: datetime, owner: bool = False
) -> dict[str, dict[str, Any]]:
    """The stored sector block of many stocks from ONE read of the latest finished run (a constant number of
    statements, however many stocks). Same words as `context_for(...)["sector"]`; keyed by the symbol as given."""
    run = _latest_run(db, now, owner=owner)
    out: dict[str, dict[str, Any]] = {}
    for sym in {x for x in symbols if x}:
        out[sym] = (
            _sector(run, sym)
            if run is not None
            else {"status": "no_run", "sector": None, "rank": None, "in_top_sectors": None, "run_id": None}
        )
    return out


def context_for(
    db: Session,
    symbol: str | None,
    *,
    now: datetime,
    owner: bool,
    known_by: datetime | None = None,
    book: str | None = None,
) -> dict[str, Any]:
    """{market_context, sector} as of the latest finished live run at or before `now` (E2: and, with `known_by`, one
    that had finished by then, of `book`)."""
    run = _latest_run(db, now, owner=owner, known_by=known_by, book=book)
    if run is None:
        return {
            "market_context": {
                "status": "no_run",
                "mode": None,
                "reason": None,
                "run_id": None,
                "run_date": None,
            },
            "sector": {
                "status": "no_run",
                "sector": None,
                "rank": None,
                "in_top_sectors": None,
                "run_id": None,
            },
        }
    return {"market_context": _market(db, run, owner), "sector": _sector(run, symbol)}
