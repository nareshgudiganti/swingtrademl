"""Groww Tracker step 1 (#630): fills, daily marks, buy-date and recommendation columns

Additive only: two new tables, nullable or defaulted new columns. Display-only data; nothing in trading,
sizing, exits or the bot's Brain run reads it.

Revision ID: growwfills01
Revises: cofilings01
Create Date: 2026-12-04 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "growwfills01"
down_revision: str | None = "cofilings01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "groww_fills",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("groww_trade_id", sa.String(64), nullable=False),
        sa.Column("groww_order_id", sa.String(64), nullable=False),
        sa.Column("isin", sa.String(16), nullable=False),
        sa.Column("trading_symbol", sa.String(64)),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("product", sa.String(8)),
        sa.Column("quantity", sa.Float, nullable=False),
        sa.Column("price", sa.Float, nullable=False),
        sa.Column("traded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trade_date", sa.Date, nullable=False),
        sa.Column("first_sync_id", sa.Integer, sa.ForeignKey("groww_syncs.id", ondelete="SET NULL")),
        sa.Column("item_id", sa.Integer, sa.ForeignKey("user_watchlist_items.id", ondelete="SET NULL")),
        sa.Column("sale_id", sa.Integer, sa.ForeignKey("user_watchlist_sales.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("groww_trade_id", name="uq_groww_fills_trade_id"),
        sa.UniqueConstraint("sale_id", name="uq_groww_fills_sale_id"),
    )
    op.create_index("ix_groww_fills_isin_traded_at", "groww_fills", ["isin", "traded_at"])

    op.create_table(
        "groww_daily_marks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "item_id",
            sa.Integer,
            sa.ForeignKey("user_watchlist_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("session_date", sa.Date, nullable=False),
        sa.Column("close", sa.Float),
        sa.Column("quantity", sa.Float),
        sa.Column("model_score", sa.Float),
        sa.Column("model_name", sa.String(64)),
        sa.Column("brain_word", sa.String(12)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("item_id", "session_date", name="uq_groww_daily_marks_item_session"),
    )
    op.create_index("ix_groww_daily_marks_user_id", "groww_daily_marks", ["user_id"])

    op.add_column("groww_syncs", sa.Column("fills_status", sa.String(16)))
    op.add_column("groww_syncs", sa.Column("fills_count", sa.Integer))

    op.add_column(
        "user_watchlist_items",
        sa.Column("buy_date_known", sa.Boolean, server_default=sa.true(), nullable=False),
    )
    op.add_column("user_watchlist_items", sa.Column("rec_brain_decision_id", sa.BigInteger))
    op.add_column("user_watchlist_items", sa.Column("rec_signal_id", sa.BigInteger))
    op.add_column("user_watchlist_items", sa.Column("rec_state", sa.String(12)))
    # Rows a sync created before this revision got the sync day as their buy date: it was never a real date,
    # so which recommendation the buy followed is unknown too.
    op.execute(
        "UPDATE user_watchlist_items SET buy_date_known = false, rec_state = 'unknown' WHERE source = 'groww'"
    )


def downgrade() -> None:
    op.drop_column("user_watchlist_items", "rec_state")
    op.drop_column("user_watchlist_items", "rec_signal_id")
    op.drop_column("user_watchlist_items", "rec_brain_decision_id")
    op.drop_column("user_watchlist_items", "buy_date_known")
    op.drop_column("groww_syncs", "fills_count")
    op.drop_column("groww_syncs", "fills_status")
    op.drop_index("ix_groww_daily_marks_user_id", table_name="groww_daily_marks")
    op.drop_table("groww_daily_marks")
    op.drop_index("ix_groww_fills_isin_traded_at", table_name="groww_fills")
    op.drop_table("groww_fills")
