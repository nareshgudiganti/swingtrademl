"""The permanent scan-attempt record (V2-M01-T03 S3).

Add-only (a database trigger in the migration refuses UPDATE, DELETE and TRUNCATE) and kept permanently.
One row per state an attempt reaches, so a `running` row with no later row is an attempt that never
recorded an end. Nothing in trading, sizing, exits, orders or the brain reads it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base

STATES = ("waiting", "running", "partial", "complete", "gave_up", "interrupted", "error")


class ScanAttemptRow(Base):
    __tablename__ = "scan_attempts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    target_session: Mapped[date] = mapped_column(Date)
    scan_key: Mapped[str] = mapped_column(String(64))  # the score ledger's key, 'v1:<session>'
    triggered_by: Mapped[str] = mapped_column(String(16))  # scheduled, retry, recovery, manual
    attempt_no: Mapped[int | None] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Copy of each scanned strategy's settings, its own symbol list and the stocks it covered, and their hash.
    # JSON null is stored as SQL NULL: empty means "not recorded".
    strategies: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON(none_as_null=True))
    universe_count: Mapped[int | None] = mapped_column(Integer)
    settings_hash: Mapped[str | None] = mapped_column(String(64))
    app_commit: Mapped[str | None] = mapped_column(String(12))
    prices_ready: Mapped[bool | None] = mapped_column(Boolean)
    waiting_reason: Mapped[str | None] = mapped_column(Text)
    error_kind: Mapped[str | None] = mapped_column(String(80))  # the exception's class name, never its text
    strategies_run: Mapped[int | None] = mapped_column(Integer)
    instruments_evaluated: Mapped[int | None] = mapped_column(Integer)
    signals_generated: Mapped[int | None] = mapped_column(Integer)
    buys: Mapped[int | None] = mapped_column(Integer)
    exits: Mapped[int | None] = mapped_column(Integer)
    executed: Mapped[int | None] = mapped_column(Integer)
    error_count: Mapped[int | None] = mapped_column(Integer)
    skipped: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))  # the full skipped list

    __table_args__ = (
        Index("ix_scan_attempts_session", "target_session", "id"),
        CheckConstraint(
            "state IN ('waiting', 'running', 'partial', 'complete', 'gave_up', 'interrupted', 'error')",
            name="state",
        ),
    )
