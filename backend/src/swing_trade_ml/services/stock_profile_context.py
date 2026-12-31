# ruff: noqa: E501 (long explanatory lines)
"""Market and sector context for one stock's profile (#390, INT-03 item 5). Read only.

Both blocks come from what the latest finished brain run already stored: the run's banner (mode and reason; the
inputs through `services.market_context`, the one record every screen reads) and its stored M11 sector table
(`brain_runs.context["sectors"]`). Nothing is recomputed per stock. The run is the newest live nightly run finished
by the read time (services/brain_runs), so the answer is as of that run (no look-ahead). A thing the run does not have is an explicit
status ("no_run", "no_sector", "not_ranked"), never a zero or an omitted block. No account figures.
Every view reads the paper book; only a past view of the owner can ask for another one.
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
from swing_trade_ml.services import brain_runs, market_context, public_verdict

log = get_logger(__name__)

#: "Top sectors" when the sector gate is off (gate off = 0): the owner's 9 Oct "top 5 sectors" decision.
DEFAULT_TOP_SECTORS = 5
STRICTNESS: dict[str | None, int] = {"NORMAL": 0, "DEFENSIVE": 1, "NO_NEW_TRADES": 2}
NO_SECTOR_NOTE = "This stock has no sector in the brain's sector map, so it has no sector strength rank."
NOT_RANKED_NOTE = (
    "The latest run has no strength rank for this sector (too little history, or the sector module was off)."
)


def _latest_run(
    db: Session, now: datetime, *, known_by: datetime | None = None, book: str | None = None
) -> BrainRun | None:
    """The night that every screen and trading read, as it stood at `now`. A past view (`known_by`, V2-M02-T02 E2)
    names its own time and book; every other view reads the paper book, for the owner too."""
    return brain_runs.newest_known_by(db, book or "paper", known_by or now)


def _run_date(run: BrainRun) -> str:
    return run.as_of.astimezone(IST).date().isoformat()


def _run_at(run: BrainRun) -> str:
    return run.as_of.astimezone(IST).isoformat(timespec="minutes")


def _reason(run: BrainRun, owner: bool) -> str | None:
    if not owner and public_verdict.is_owner_pause(run.banner_headline):
        return public_verdict.PUBLIC_PAUSE_LINE  # the owner's typed pause text is the owner's
    return run.banner_headline


def stricter_daytime_check(
    db: Session, night: BrainRun | None, now: datetime, owner: bool
) -> dict[str, Any] | None:
    """The newest daytime or "why" run of the paper book after `night`, only when its market mode is stricter. The
    mood above is the nightly one, as on every screen, so this keeps the daytime warning beside it (the stock page and
    the newest nightly answer that Today, Market, Portfolio and Reports read). It decides nothing.
    Runs are compared by `as_of`: a scheduled run is stored when it ends, so its `started_at` is late."""
    query = select(BrainRun).where(
        BrainRun.kind != "nightly",
        BrainRun.live.is_(True),
        BrainRun.status == "done",
        BrainRun.book == "paper",
        BrainRun.finished_at <= now,
    )
    if night is not None:
        query = query.where(BrainRun.as_of > night.as_of)
    run = db.scalars(query.order_by(BrainRun.as_of.desc(), BrainRun.id.desc()).limit(1)).first()
    night_mode = night.banner_mode if night is not None else None
    if run is None or STRICTNESS.get(run.banner_mode, 0) <= STRICTNESS.get(night_mode, 0):
        return None
    return {"run_id": run.id, "run_at": _run_at(run), "mode": run.banner_mode, "reason": _reason(run, owner)}


def _market(db: Session, run: BrainRun, owner: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "status": "available",
        "run_id": run.id,
        "run_date": _run_date(run),
        "run_at": _run_at(run),
        "mode": run.banner_mode,
        "reason": _reason(run, owner),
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
    statements, however many stocks). Same words as `context_for(...)["sector"]`; keyed by the symbol as given.
    `owner` changes nothing any more; callers still pass it."""
    run = _latest_run(db, now)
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
    """{market_context, sector} as of the newest night finished by `now` (E2: by `known_by`, of `book`)."""
    run = _latest_run(db, now, known_by=known_by, book=book)
    # A past view shows the night as it stood; only the current view carries a newer daytime warning.
    warning = stricter_daytime_check(db, run, now, owner) if known_by is None else None
    if run is None:
        return {
            "market_context": {
                "status": "no_run",
                "mode": None,
                "reason": None,
                "run_id": None,
                "run_date": None,
                "run_at": None,
                "stricter_daytime_check": warning,
            },
            "sector": {
                "status": "no_run",
                "sector": None,
                "rank": None,
                "in_top_sectors": None,
                "run_id": None,
            },
        }
    market = {**_market(db, run, owner), "stricter_daytime_check": warning}
    return {"market_context": market, "sector": _sector(run, symbol)}
