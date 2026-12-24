"""Dated strategy symbol lists for point-in-time replays (V2-M01-T07 slice S3).

The brain's universe is the watchlist plus the symbols version 1's active auto strategies scan. The watchlist
has a daily snapshot; this is the same for the strategy lists. The first record of a day wins and is never
rewritten, so what a replay of that day read cannot change later. There is no backfill: a day before the first
record has none.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.core.strategy_policy import STAGED_TYPES
from swing_trade_ml.db.models.strategy_symbols import StrategySymbolSnapshot
from swing_trade_ml.db.models.trading import Strategy
from swing_trade_ml.services.watchlist_snapshots import snapshot_date_ist

log = get_logger(__name__)


def record_strategy_symbols(db: Session, *, now: datetime | None = None) -> bool:
    """Record today's (IST) strategy lists unless the day already has a record. True when a row was written.

    The day always comes from the clock, so today's lists can never be filed under a past day. The strategies
    are those `brain/universe._strategy_scan_symbols` counts (a test pins the two). The caller commits.
    """
    day = snapshot_date_ist(now)
    rows = db.execute(
        select(Strategy.id, Strategy.name, Strategy.symbols)
        .where(
            Strategy.is_active.is_(True),
            Strategy.execution_mode == "auto",
            Strategy.strategy_type.not_in(sorted(STAGED_TYPES)),
        )
        .order_by(Strategy.id)
    ).all()
    strategies = [
        {"id": sid, "name": name, "symbols": sorted({s.upper() for s in (symbols or [])})}
        for sid, name, symbols in rows
    ]
    written = db.execute(
        pg_insert(StrategySymbolSnapshot)
        .values(snapshot_date=day, strategies=strategies)
        .on_conflict_do_nothing(index_elements=["snapshot_date"])
        .returning(StrategySymbolSnapshot.snapshot_date)
    ).first()
    log.info("strategy_symbols.snapshot", date=day.isoformat(), written=written is not None)
    return written is not None


def _record_on(db: Session, day: date) -> StrategySymbolSnapshot | None:
    """The newest record dated on or before `day` (never a later one)."""
    return db.execute(
        select(StrategySymbolSnapshot)
        .where(StrategySymbolSnapshot.snapshot_date <= day)
        .order_by(StrategySymbolSnapshot.snapshot_date.desc())
        .limit(1)
    ).scalar_one_or_none()


def strategy_record_date(db: Session, day: date) -> date | None:
    """The day of the record that answers for `day`, or None when the record had not started."""
    row = _record_on(db, day)
    return None if row is None else row.snapshot_date


def strategy_symbols_as_of(db: Session, day: date) -> tuple[str, ...] | None:
    """The strategy symbols recorded for `day`, sorted. None: no record on or before `day`."""
    row = _record_on(db, day)
    if row is None:
        return None
    return tuple(sorted({s for entry in row.strategies for s in entry["symbols"]}))
