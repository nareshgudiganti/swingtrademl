"""Copies of saved M02 inputs that a price correction removed (V2-M01-T04 D2).

Append-only (a database trigger in the migration refuses UPDATE, DELETE and TRUNCATE) and kept permanently.
Written only by `services/feature_snapshots.py`, in the same transaction as the delete. No foreign keys: a
kept copy never changes because a run or a row it names is removed. Nothing in trading or the brain reads it.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, Float, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base


class FeatureSnapshotHistory(Base):
    __tablename__ = "feature_snapshot_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(BigInteger)  # the deleted feature_snapshots row's id
    symbol: Mapped[str] = mapped_column(String(64))
    bar_date: Mapped[date] = mapped_column(Date)
    feature_set_version: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[str | None] = mapped_column(String(40))  # the run whose inputs these are
    close: Mapped[float] = mapped_column(Float)
    atr_14: Mapped[float | None] = mapped_column(Float)
    adv_inr_20: Mapped[float | None] = mapped_column(Float)
    features: Mapped[dict] = mapped_column(JSONB)
    original_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str] = mapped_column(String(32))  # price_correction
    corrected_from: Mapped[date] = mapped_column(Date)  # first bar day the correction touched
    content_hash: Mapped[str] = mapped_column(String(64))

    __table_args__ = (
        Index("ix_feature_snapshot_history_run", "run_id", "symbol"),
        Index("ix_feature_snapshot_history_symbol", "symbol", "bar_date"),
    )
