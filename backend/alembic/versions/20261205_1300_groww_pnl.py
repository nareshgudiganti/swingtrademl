"""Groww P&L report upload (#715): two new tables, groww_pnl_files and groww_pnl_trades.

Additive only. Nothing in trading, sizing or the Brain reads them. Downgrade drops both.

Revision ID: growwpnl01
Revises: growwsecid01
Create Date: 2026-12-05 13:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "growwpnl01"
down_revision: str | None = "growwsecid01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _user_id() -> sa.Column:
    return sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "groww_pnl_files",
        sa.Column("id", sa.Integer, primary_key=True),
        _user_id(),
        sa.Column("period_start", sa.Date, nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("summary", postgresql.JSONB, nullable=False),
        sa.Column("trades_count", sa.Integer, nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_groww_pnl_files_user_id", "groww_pnl_files", ["user_id"])
    op.create_table(
        "groww_pnl_trades",
        sa.Column("id", sa.Integer, primary_key=True),
        _user_id(),
        sa.Column("isin", sa.String(16), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("quantity", sa.Float, nullable=False),
        sa.Column("buy_date", sa.Date),
        sa.Column("buy_price", sa.Float),
        sa.Column("buy_value", sa.Float, nullable=False),
        sa.Column("sell_date", sa.Date, nullable=False),
        sa.Column("sell_price", sa.Float),
        sa.Column("sell_value", sa.Float, nullable=False),
        sa.Column("pnl", sa.Float, nullable=False),
        sa.Column("remark", sa.String(64)),
    )
    op.create_index("ix_groww_pnl_trades_user_id", "groww_pnl_trades", ["user_id"])
    op.create_index("ix_groww_pnl_trades_sell_date", "groww_pnl_trades", ["sell_date"])


def downgrade() -> None:
    op.drop_table("groww_pnl_trades")
    op.drop_table("groww_pnl_files")
