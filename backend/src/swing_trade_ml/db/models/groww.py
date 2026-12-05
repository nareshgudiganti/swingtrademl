"""Groww holdings sync: one row per sync, what each sync returned, and saved stock matches.

Display/tracking only. Nothing here places or changes an order, and nothing in trading,
sizing, exits or the brain reads it.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    true,
)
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
    # The stock's permanent identity (#715 G1). NULL = not recognised or two identifiers disagreed.
    security_id: Mapped[int | None] = mapped_column(
        ForeignKey("securities.id", ondelete="RESTRICT", name="fk_groww_holdings_security_id"), index=True
    )


FILLS_OK = "ok"
FILLS_FAILED = "failed"
SIDE_BUY = "BUY"
SIDE_SELL = "SELL"
# groww_fills.source (#687): captured live from the Groww API, or backfilled from an exported report.
FILL_SOURCE_API = "api"
FILL_SOURCE_IMPORT = "import"
# groww_fills.rec_state (#687): the advice that was out before the trade executed.
REC_LINKED = "linked"
REC_UNLINKED = "unlinked"
REC_UNRESOLVED = "unresolved"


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
    groww_order_id: Mapped[str | None] = mapped_column(String(64))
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
    # #687: where this fill came from. A report row with no trade id is stored under an "imp:" key.
    source: Mapped[str] = mapped_column(String(8), default=FILL_SOURCE_API, server_default=FILL_SOURCE_API)
    # False when the report gave only a date (`traded_at` is then IST midnight: "some time that day").
    time_known: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    import_batch_id: Mapped[int | None] = mapped_column(
        ForeignKey("groww_import_batches.id", ondelete="SET NULL")
    )
    # The advice link of a buy: linked | unlinked | unresolved, with the reason and the matched ids.
    rec_state: Mapped[str | None] = mapped_column(String(12))
    rec_reason: Mapped[str | None] = mapped_column(String(32))
    rec_brain_decision_id: Mapped[int | None] = mapped_column(BigInteger)
    rec_signal_id: Mapped[int | None] = mapped_column(BigInteger)
    # The stock's permanent identity (#715 G1). NULL = not recognised or two identifiers disagreed.
    security_id: Mapped[int | None] = mapped_column(
        ForeignKey("securities.id", ondelete="RESTRICT", name="fk_groww_fills_security_id"), index=True
    )


class GrowwImportBatch(Base):
    """One applied report import (#687): provenance only. Hashes and counts, never the file or its rows."""

    __tablename__ = "groww_import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    file_name_hash: Mapped[str | None] = mapped_column(String(64))
    rows_total: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rows_new: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rows_present: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rows_unresolved: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rows_invalid: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    preview_token: Mapped[str] = mapped_column(String(64))


class GrowwPnlFile(Base):
    """One uploaded Groww "Stocks P&L report": its period and Groww's own totals. The file is not kept."""

    __tablename__ = "groww_pnl_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)  # realised, unrealised, charges {name: amount}
    trades_count: Mapped[int] = mapped_column(Integer)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GrowwPnlTrade(Base):
    """One completed buy-and-sell from the Groww P&L report, as Groww matched it."""

    __tablename__ = "groww_pnl_trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    isin: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(160))
    quantity: Mapped[float] = mapped_column(Float)
    buy_date: Mapped[date | None] = mapped_column(Date)
    buy_price: Mapped[float | None] = mapped_column(Float)
    buy_value: Mapped[float] = mapped_column(Float)
    sell_date: Mapped[date] = mapped_column(Date, index=True)
    sell_price: Mapped[float | None] = mapped_column(Float)
    sell_value: Mapped[float] = mapped_column(Float)
    pnl: Mapped[float] = mapped_column(Float)
    remark: Mapped[str | None] = mapped_column(String(64))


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
