"""Groww holdings Brain review (#388 phase 2): one display-only row per tracker row and market session

Additive only: a new table, kept apart from every Brain run table.

Revision ID: growwreview01
Revises: growwsync01
Create Date: 2026-12-01 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "growwreview01"
down_revision: str | None = "growwsync01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "groww_brain_reviews",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "item_id",
            sa.Integer,
            sa.ForeignKey("user_watchlist_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("buy_date", sa.Date, nullable=False),
        sa.Column("session_date", sa.Date, nullable=False),
        sa.Column("word", sa.String(12)),
        sa.Column("reasons", postgresql.JSONB, server_default="[]", nullable=False),
        sa.Column("market_mode", sa.String(16)),
        sa.Column("fell_back", postgresql.JSONB, server_default="[]", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("item_id", "session_date", name="uq_groww_brain_reviews_item_session"),
    )
    op.create_index("ix_groww_brain_reviews_user_id", "groww_brain_reviews", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_groww_brain_reviews_user_id", table_name="groww_brain_reviews")
    op.drop_table("groww_brain_reviews")
