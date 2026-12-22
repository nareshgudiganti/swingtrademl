"""Per-run data manifest (Service 1 gaps #5 / #8 lite)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from swing_trade_ml.brain import contracts as c
from swing_trade_ml.brain.connectors import connector_status
from swing_trade_ml.brain.context import BrainContext
from swing_trade_ml.brain.modules.m02_perception.snapshot import feature_set_version
from swing_trade_ml.brain.score_evidence import scoring_model_record
from swing_trade_ml.db.models.brain import BrainRun
from swing_trade_ml.db.models.feeds import BlockDeal, DailyDelivery, InstitutionalFlow
from swing_trade_ml.db.models.market import (
    Candle,
    CandleArrival,
    CandleCorrection,
    Instrument,
    WatchlistSnapshot,
)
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
        # Manifest v2 (V2-M01-T02 N2). Every key below is computed only from rows known on or before the run's
        # as_of (the known-at rule): a replay cannot describe data that reached us after its own date.
        # A key that
        # cannot be computed is None ("not recorded"), never a guess, and never fails the run.
        "manifest_version": 2,
        "price_basis": "as_traded",  # stored prices are not adjusted for splits or bonuses (#464)
        "price_source": "kite_historical",  # the only writer of candles, services/ingestion.py
        "bars": _safe(db, _bars_record, request, universe),
        "feeds_latest_created_at": _safe(db, _feeds_record, request),
        # Live runs: corrections since the previous live run of this kind and book.
        # Replays: corrections known by
        # as_of. Each run stores the form that applies; the other is None.
        "corrections_since_previous_live_run": _safe(db, _corrections_since_previous_run, request, universe)
        if request.live
        else None,
        "corrections_known_by_as_of": None
        if request.live
        else _safe(db, _corrections_known_by, request, universe),
        # V2-M01-T07 S2: the universe the run was given (holdings are not in it). Added to v2; use .get.
        "universe_symbols": _universe_symbols_record(universe),
    }


# The most stocks whose symbols are listed in one manifest. About 11 KB at the cap, worst case (a symbol is
# at most 20 characters). Above it only the count and the hash are kept, so the stored run context stays
# small however large the universe grows. The watchlist is a few dozen stocks, so the list is normally full.
UNIVERSE_SYMBOLS_CAP = 500
NL = chr(10)  # the separator the hash is taken over


def canonical_symbols(universe: tuple[str, ...]) -> list[str]:
    """The canonical form of a universe: each symbol stripped and upper-cased, empty ones dropped, duplicates
    removed, sorted ascending by code point. Any input order, duplicates or letter case give the same list."""
    return sorted({s.strip().upper() for s in universe if s and s.strip()})


def universe_fingerprint(symbols: list[str]) -> str:
    """SHA-256 (hex) of the canonical symbols joined by a newline (no trailing newline), encoded as UTF-8.
    The empty universe hashes the empty string."""
    return hashlib.sha256(NL.join(symbols).encode("utf-8")).hexdigest()


def _universe_symbols_record(universe: tuple[str, ...]) -> dict | None:
    """`{"count", "sha256", "symbols", "truncated"}` for the stocks the run used (canonical form above).
    `symbols` is the list while it has at most UNIVERSE_SYMBOLS_CAP stocks; above that it is None and
    `truncated` is True (the count and the hash are always kept). `count` is the number of distinct canonical
    symbols (`universe_count` is the length of the given tuple; the brain's universe builders already
    de-duplicate, so they agree). Pure (no query). None when it cannot be built: a display record never fails
    a run."""
    try:
        symbols = canonical_symbols(universe)
        keep = len(symbols) <= UNIVERSE_SYMBOLS_CAP
        return {
            "count": len(symbols),
            "sha256": universe_fingerprint(symbols),
            "symbols": symbols if keep else None,
            "truncated": not keep,
        }
    except Exception:  # noqa: BLE001
        return None


def _safe(db: Session, fn, *args) -> Any:
    """Run one manifest query inside a savepoint: if it fails the savepoint is rolled back (the run's own
    transaction stays usable) and the key is None."""
    try:
        with db.begin_nested():
            return fn(db, *args)
    except Exception:  # noqa: BLE001
        return None


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _instrument_ids(universe: tuple[str, ...]):
    return select(Instrument.id).where(Instrument.tradingsymbol.in_(universe))


def _bars_record(db: Session, request: c.RunRequest, universe: tuple[str, ...]) -> dict | None:
    """The newest daily bar of each stock in the universe on or before as_of, and when each reached us.
    `bars_arrived_after_as_of_count` counts bars the reader sees (by bar date) not yet known at as_of.
    `latest_received_at` is None when the newest bar is not known yet at as_of (no arrival time on or
    before as_of)."""
    if not universe:
        return None
    latest = (
        select(Candle.instrument_id.label("iid"), func.max(Candle.ts).label("ts"))
        .where(
            Candle.interval == "day",
            Candle.ts <= request.as_of,
            Candle.instrument_id.in_(_instrument_ids(universe)),
        )
        .group_by(Candle.instrument_id)
        .subquery()
    )
    rows = db.execute(
        select(latest.c.ts, CandleArrival.received_at).select_from(
            latest.outerjoin(
                CandleArrival,
                and_(
                    CandleArrival.instrument_id == latest.c.iid,
                    CandleArrival.interval == "day",
                    CandleArrival.ts == latest.c.ts,
                ),
            )
        )
    ).all()
    if not rows:
        return None
    known = [r for _, r in rows if r is not None and r <= request.as_of]
    return {
        "latest_bar_date": max(ts for ts, _ in rows).astimezone(IST).date().isoformat(),
        "latest_received_at": _iso(max(known)) if known else None,
        "bars_without_arrival_count": sum(1 for _, r in rows if r is None),
        "bars_arrived_after_as_of_count": sum(1 for _, r in rows if r is not None and r > request.as_of),
    }


_FEED_TABLES = (
    ("delivery", DailyDelivery, DailyDelivery.trade_date),
    ("bulk and block deals", BlockDeal, BlockDeal.trade_date),
    ("FII/DII flows", InstitutionalFlow, InstitutionalFlow.trade_date),
)  # the same three feeds, in the same order, as brain/connectors.FEEDS


def _feeds_record(db: Session, request: c.RunRequest) -> dict[str, str | None]:
    """When the newest row of each side feed (trade date on or before the run day) was loaded, counting only
    rows loaded on or before as_of: the known-at time that sits beside the connectors' event-at day."""
    day = request.as_of.astimezone(IST).date()
    out: dict[str, str | None] = {}
    for name, model, trade_date in _FEED_TABLES:
        newest = db.execute(
            select(func.max(model.created_at)).where(trade_date <= day, model.created_at <= request.as_of)
        ).scalar_one_or_none()
        out[name] = _iso(newest)
    return out


def _corrections_known_by(db: Session, request: c.RunRequest, universe: tuple[str, ...]) -> int | None:
    if not universe:
        return None
    return int(
        db.execute(
            select(func.count())
            .select_from(CandleCorrection)
            .where(
                CandleCorrection.interval == "day",
                CandleCorrection.corrected_at <= request.as_of,
                CandleCorrection.instrument_id.in_(_instrument_ids(universe)),
            )
        ).scalar_one()
    )


def _corrections_since_previous_run(
    db: Session, request: c.RunRequest, universe: tuple[str, ...]
) -> int | None:
    """Daily-bar corrections for the universe made after the previous live run of this kind and book started.
    None when there was no earlier live run to measure from."""
    if not universe:
        return None
    previous = db.execute(
        select(func.max(BrainRun.started_at)).where(
            BrainRun.live.is_(True),
            BrainRun.kind == request.kind,
            BrainRun.book == request.book,
            BrainRun.status.in_(("done", "superseded")),
            BrainRun.id != request.run_id,
        )
    ).scalar_one_or_none()
    if previous is None:
        return None
    return int(
        db.execute(
            select(func.count())
            .select_from(CandleCorrection)
            .where(
                CandleCorrection.interval == "day",
                CandleCorrection.corrected_at > previous,
                CandleCorrection.corrected_at <= request.as_of,
                CandleCorrection.instrument_id.in_(_instrument_ids(universe)),
            )
        ).scalar_one()
    )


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
