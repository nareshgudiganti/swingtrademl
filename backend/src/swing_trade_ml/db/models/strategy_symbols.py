"""The dated record of what version 1's strategies scan (V2-M01-T07 slice S3)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base


class StrategySymbolSnapshot(Base):
    """One row per IST day: the symbol list of each strategy that fed the brain's universe that day.
    Add-only and kept permanently (the migration's triggers refuse UPDATE, DELETE and TRUNCATE). A day with no
    strategy stocks has a row with an empty list, so "recorded and empty" differs from "not recorded"."""

    __tablename__ = "strategy_symbol_snapshots"

    snapshot_date: Mapped[date] = mapped_column(Date, primary_key=True)
    strategies: Mapped[list[dict[str, Any]]] = mapped_column(JSON)  # [{"id", "name", "symbols"}]
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
