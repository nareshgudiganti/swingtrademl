"""The Brain's daily review of the owner's Groww holdings (#388 phase 2).

Display only and kept apart from every Brain run table (`brain_runs`, `brain_decisions`, snapshots):
nothing the practice trial or Performance counts ever reads it. One row per tracker row and market
session; a re-run on the same session replaces that day's row, older days are never changed.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base


class GrowwBrainReview(Base):
    __tablename__ = "groww_brain_reviews"
    __table_args__ = (
        UniqueConstraint("item_id", "session_date", name="uq_groww_brain_reviews_item_session"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("user_watchlist_items.id", ondelete="CASCADE"))
    symbol: Mapped[str] = mapped_column(String(64))
    # The holding's buy date when reviewed: a review is shown only while the row still has this buy date.
    buy_date: Mapped[date] = mapped_column(Date)
    session_date: Mapped[date] = mapped_column(Date)  # the market session reviewed (IST)
    # HOLD | MONITOR | REDUCE | EXIT; None = the Brain had no view of this stock (never a guessed word)
    word: Mapped[str | None] = mapped_column(String(12))
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    market_mode: Mapped[str | None] = mapped_column(String(16))
    fell_back: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
