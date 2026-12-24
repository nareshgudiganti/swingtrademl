"""M02 feature snapshot invalidation when candles are corrected (Service 1 #13).

A removed row is first copied into `feature_snapshot_history` (V2-M01-T04 D2), in the same transaction.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from swing_trade_ml.core.logging import get_logger
from swing_trade_ml.db.models.brain import FeatureSnapshot
from swing_trade_ml.db.models.feature_snapshot_history import FeatureSnapshotHistory
from swing_trade_ml.db.models.market import Instrument

log = get_logger(__name__)
IST = ZoneInfo("Asia/Kolkata")


def bar_date_from_candle_ts(ts: datetime) -> date:
    """IST calendar day for a daily candle timestamp (matches M02 `as_of`)."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.astimezone(IST).date()


def content_hash(row: FeatureSnapshot) -> str:
    """Hash over (symbol, bar date, feature-set version, close, ATR, ADV, features)."""
    payload = [
        row.symbol,
        row.bar_date.isoformat(),
        row.feature_set_version,
        row.close,
        row.atr_14,
        row.adv_inr_20,
        row.features,
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def invalidate_snapshots_from(db: Session, symbol: str, from_bar_date: date) -> int:
    """Drop stored M02 rows from `from_bar_date` onward, because a corrected bar makes them wrong.

    A nightly run saves only its own day (`m02_perception/module.py`), so only the newest day is saved again;
    deleted earlier days are not rebuilt (V2-M01-T04 audit, S3).

    Each row is copied to `feature_snapshot_history` before it is deleted. Only the copied rows are deleted,
    and a failed copy raises before any delete is sent. The caller commits or rolls back both together.
    """
    rows = list(
        db.scalars(
            select(FeatureSnapshot)
            .where(
                FeatureSnapshot.symbol == symbol,
                FeatureSnapshot.bar_date >= from_bar_date,
            )
            .order_by(FeatureSnapshot.bar_date, FeatureSnapshot.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    count = len(rows)
    if count:
        db.add_all(
            FeatureSnapshotHistory(
                snapshot_id=row.id,
                symbol=row.symbol,
                bar_date=row.bar_date,
                feature_set_version=row.feature_set_version,
                run_id=row.run_id,
                close=row.close,
                atr_14=row.atr_14,
                adv_inr_20=row.adv_inr_20,
                features=row.features,
                original_created_at=row.created_at,
                reason="price_correction",
                corrected_from=from_bar_date,
                content_hash=content_hash(row),
            )
            for row in rows
        )
        db.flush()  # the copy is in the database before the delete is sent
        db.execute(delete(FeatureSnapshot).where(FeatureSnapshot.id.in_([row.id for row in rows])))
        log.info(
            "feature_snapshots.invalidated",
            symbol=symbol,
            from_date=from_bar_date.isoformat(),
            count=count,
        )
    return count


def invalidate_snapshots_for_candle_corrections(
    db: Session,
    instrument_id: int,
    interval: str,
    correction_ts: list[datetime],
) -> int:
    """After a daily bar overwrite, invalidate affected brain feature snapshots."""
    if interval != "day" or not correction_ts:
        return 0
    symbol = db.execute(
        select(Instrument.tradingsymbol).where(Instrument.id == instrument_id)
    ).scalar_one_or_none()
    if not symbol:
        return 0
    from_date = min(bar_date_from_candle_ts(ts) for ts in correction_ts)
    return invalidate_snapshots_from(db, symbol, from_date)
