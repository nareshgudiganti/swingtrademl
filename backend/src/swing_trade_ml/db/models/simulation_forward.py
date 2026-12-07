"""The daily forward observation tables (migration forward01, #284). Synthetic research data only; written and
read through `simulation/forward_store.py`."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base


def _security() -> Mapped[int]:
    return mapped_column(BigInteger, ForeignKey("securities.id", ondelete="RESTRICT"))


def _stamp() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class SimForwardRun(Base):
    __tablename__ = "sim_forward_runs"

    run_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    config: Mapped[dict] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = _stamp()


class SimInput(Base):
    __tablename__ = "sim_inputs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_key: Mapped[str] = mapped_column(String(64))
    session_date: Mapped[date] = mapped_column(Date)
    security_id: Mapped[int] = _security()
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = _stamp()

    __table_args__ = (UniqueConstraint("run_key", "session_date", "security_id", name="uq_sim_inputs_key"),)


class SimDecision(Base):
    __tablename__ = "sim_decisions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_key: Mapped[str] = mapped_column(String(64))
    session_date: Mapped[date] = mapped_column(Date)
    scope: Mapped[str] = mapped_column(String(24))  # momentum, model_only, or a Brain portfolio's persona key
    security_id: Mapped[int] = _security()
    symbol: Mapped[str] = mapped_column(String(64))
    score: Mapped[float] = mapped_column(Float)
    sector: Mapped[str | None] = mapped_column(String(64))
    block_reason: Mapped[str | None] = mapped_column(Text)
    rule_ref: Mapped[str | None] = mapped_column(String(64))
    prediction_id: Mapped[int | None] = mapped_column(BigInteger)
    provenance: Mapped[str | None] = mapped_column(String(24))
    created_at: Mapped[datetime] = _stamp()

    __table_args__ = (
        UniqueConstraint("run_key", "session_date", "scope", "security_id", name="uq_sim_decisions_key"),
    )


class SimJobDay(Base):
    __tablename__ = "sim_job_days"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_key: Mapped[str] = mapped_column(String(64))
    session_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(Text, server_default="")
    market_mode: Mapped[str | None] = mapped_column(String(24))
    mode_source: Mapped[str] = mapped_column(String(12), server_default="unknown")
    runtime_s: Mapped[float | None] = mapped_column(Float)
    data: Mapped[dict | None] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = _stamp()

    __table_args__ = (
        UniqueConstraint("run_key", "session_date", name="uq_sim_job_days_key"),
        CheckConstraint("status IN ('complete','late','incomplete','failed')", name="ck_sim_job_days_status"),
    )


class SimCheck(Base):
    __tablename__ = "sim_checks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_key: Mapped[str] = mapped_column(String(64))
    session_date: Mapped[date] = mapped_column(Date)
    name: Mapped[str] = mapped_column(String(64))
    component: Mapped[str] = mapped_column(String(32))
    expected: Mapped[str] = mapped_column(Text)
    actual: Mapped[str] = mapped_column(Text)
    passed: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = _stamp()

    __table_args__ = (UniqueConstraint("run_key", "session_date", "name", name="uq_sim_checks_key"),)


class SimReview(Base):
    __tablename__ = "sim_reviews"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_key: Mapped[str] = mapped_column(String(64))
    session_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str] = mapped_column(Text, server_default="")
    issue_ref: Mapped[str] = mapped_column(String(128), server_default="")
    updated_at: Mapped[datetime] = _stamp()

    __table_args__ = (
        UniqueConstraint("run_key", "session_date", name="uq_sim_reviews_key"),
        CheckConstraint(
            "status IN ('not_reviewed','reviewed','issue','follow_up')", name="ck_sim_reviews_status"
        ),
    )
