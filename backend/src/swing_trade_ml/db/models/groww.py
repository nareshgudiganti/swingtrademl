"""Groww holdings sync: one row per sync, what each sync returned, and saved stock matches.

Display/tracking only. Nothing here places or changes an order, and nothing in trading,
sizing, exits or the brain reads it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base, TimestampMixin

# groww_syncs.status
SYNC_COMPLETE = "complete"
SYNC_PARTIAL = "partial"
SYNC_FAILED = "failed"
SYNC_EMPTY = "empty_unconfirmed"

# groww_holdings.match_state
MATCH_CONFIRMED = "confirmed"
MATCH_SUGGESTED = "suggested"
MATCH_NEEDS = "needs_matching"

# user_watchlist_items.held_state
HELD = "held"
NOT_HELD = "not_held"
HELD_UNKNOWN = "unknown"

# user_watchlist_items.source
SOURCE_MANUAL = "manual"
SOURCE_GROWW = "groww"


class GrowwSync(Base):
    __tablename__ = "groww_syncs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trigger: Mapped[str] = mapped_column(String(16))  # scheduled | manual
    status: Mapped[str] = mapped_column(String(24))
    holdings_count: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))
    # The day's orders and fills (#630): ok | failed; None on syncs before fills were read.
    fills_status: Mapped[str | None] = mapped_column(String(16))
    fills_count: Mapped[int | None] = mapped_column(Integer)


class GrowwHolding(Base):
    __tablename__ = "groww_holdings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sync_id: Mapped[int] = mapped_column(ForeignKey("groww_syncs.id", ondelete="CASCADE"), index=True)
    isin: Mapped[str] = mapped_column(String(16), index=True)
    trading_symbol: Mapped[str | None] = mapped_column(String(64))
    quantity: Mapped[float | None] = mapped_column(Float)
    average_price: Mapped[float | None] = mapped_column(Float)
    # pledge / T1 / locked quantities as Groww reports them
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"))
    match_state: Mapped[str] = mapped_column(String(16))


FILLS_OK = "ok"
FILLS_FAILED = "failed"
SIDE_BUY = "BUY"
SIDE_SELL = "SELL"


class GrowwFill(Base):
    """One executed fill of a Groww order (#630). Stored once per `groww_trade_id`, used once: a sell fill
    becomes at most one sale record (`sale_id`, unique)."""

    __tablename__ = "groww_fills"
    __table_args__ = (
        UniqueConstraint("groww_trade_id", name="uq_groww_fills_trade_id"),
        UniqueConstraint("sale_id", name="uq_groww_fills_sale_id"),
        Index("ix_groww_fills_isin_traded_at", "isin", "traded_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    groww_trade_id: Mapped[str] = mapped_column(String(64))
    groww_order_id: Mapped[str] = mapped_column(String(64))
    isin: Mapped[str] = mapped_column(String(16))
    trading_symbol: Mapped[str | None] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))  # BUY | SELL
    product: Mapped[str | None] = mapped_column(String(8))  # CNC | MIS | NRML
    quantity: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    traded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trade_date: Mapped[date] = mapped_column(Date)  # IST
    first_sync_id: Mapped[int | None] = mapped_column(ForeignKey("groww_syncs.id", ondelete="SET NULL"))
    item_id: Mapped[int | None] = mapped_column(ForeignKey("user_watchlist_items.id", ondelete="SET NULL"))
    sale_id: Mapped[int | None] = mapped_column(ForeignKey("user_watchlist_sales.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GrowwDailyMark(Base):
    """One held Groww stock on one market session (#630): close, quantity, model score, Brain word."""

    __tablename__ = "groww_daily_marks"
    __table_args__ = (UniqueConstraint("item_id", "session_date", name="uq_groww_daily_marks_item_session"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("user_watchlist_items.id", ondelete="CASCADE"))
    symbol: Mapped[str] = mapped_column(String(64))
    session_date: Mapped[date] = mapped_column(Date)
    close: Mapped[float | None] = mapped_column(Float)
    quantity: Mapped[float | None] = mapped_column(Float)
    model_score: Mapped[float | None] = mapped_column(Float)
    model_name: Mapped[str | None] = mapped_column(String(64))
    brain_word: Mapped[str | None] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StockAlias(Base, TimestampMixin):
    """A confirmed match between an outside stock id (Groww ISIN) and our instrument."""

    __tablename__ = "stock_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(16))
    external_id: Mapped[str] = mapped_column(String(32))
    external_symbol: Mapped[str | None] = mapped_column(String(64))
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"))
    confirmed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="uq_stock_aliases_provider_external_id"),
    )
