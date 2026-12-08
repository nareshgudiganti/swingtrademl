"""Each signed-in person's own watchlist (new look, wave 2: "My Watchlist").

A personal list of stocks to keep an eye on, nothing more. It is NOT the bot's
global watchlist (`instruments.is_watchlisted`, which decides which stocks get
prices and are scanned) and nothing in trading, sizing, exits or the brain reads
it. One row per (person, stock): removing a stock only stamps `removed_at` (so
it shows under "Removed"), and adding it again clears the stamp.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from swing_trade_ml.db.base import Base, TimestampMixin, utcnow


class UserWatchlistItem(Base, TimestampMixin):
    __tablename__ = "user_watchlist_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), default=utcnow
    )
    # Null while the stock is on the list; set when the person removes it.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(200))
    # The person's own real buy price (e.g. in Groww). Display only; nothing trades on it.
    buy_price: Mapped[float | None] = mapped_column(Float)
    # How many shares the person bought. Display only (invested / profit in rupees).
    quantity: Mapped[float | None] = mapped_column(Float)
    # Groww sync link (manual rows keep the defaults and behave exactly as before).
    source: Mapped[str] = mapped_column(String(16), default="manual", server_default="manual")
    groww_isin: Mapped[str | None] = mapped_column(String(16))
    held_state: Mapped[str] = mapped_column(String(16), default="unknown", server_default="unknown")
    groww_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # False when `added_at` is only the day a Groww sync first saw the stock (no buy fill): the page shows
    # "buy date unknown" and the day-15 exit is paused (#630, D4 D).
    buy_date_known: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # The recommendation this buy followed (#630, D6): the latest Brain TRADE idea and the latest BUY
    # signal for the stock in the 5 trading days up to the buy date. rec_state: followed | own_pick | unknown.
    rec_brain_decision_id: Mapped[int | None] = mapped_column(BigInteger)
    rec_signal_id: Mapped[int | None] = mapped_column(BigInteger)
    rec_state: Mapped[str | None] = mapped_column(String(12))
    # The stock's permanent identity (#389). Null until linked by the owner-approved backfill; nothing reads it yet.
    security_id: Mapped[int | None] = mapped_column(
        ForeignKey("securities.id", ondelete="RESTRICT", name="fk_user_watchlist_items_security_id"), index=True
    )

    __table_args__ = (UniqueConstraint("user_id", "symbol", name="uq_user_watchlist_items_user_symbol"),)


class UserWatchlistSale(Base, TimestampMixin):
    """One sold stock in the Groww Tracker's "Sold records". Display only: the app sells nothing.

    A row per sale (not a flag on the list item) so selling, adding the stock again and selling
    again keeps every result. The entry price is saved at the time of the sale so the record
    never changes when prices or the list item are edited later.
    """

    __tablename__ = "user_watchlist_sales"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    bought_on: Mapped[date] = mapped_column(Date)
    entry_price: Mapped[float] = mapped_column(Float)
    # your_price | added_close, same meaning as in the tracker
    entry_source: Mapped[str] = mapped_column(String(16))
    quantity: Mapped[float | None] = mapped_column(Float)
    sell_price: Mapped[float] = mapped_column(Float)
    sold_on: Mapped[date] = mapped_column(Date)


class UserWatchlistItemChange(Base):
    """Append-only history of values a sync (or the person) overwrote on a list item."""

    __tablename__ = "user_watchlist_item_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(
        ForeignKey("user_watchlist_items.id", ondelete="CASCADE"), index=True
    )
    field: Mapped[str] = mapped_column(String(32))
    # Stringified numbers or dates; null when there was no value.
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    changed_by: Mapped[str] = mapped_column(String(16))  # groww_sync | user
    sync_id: Mapped[int | None] = mapped_column(ForeignKey("groww_syncs.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
