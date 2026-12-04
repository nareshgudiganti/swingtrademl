"""Groww Tracker trade backfill (#687): where a fill came from, how it links to advice, import batches

Additive only (one new table, new nullable or defaulted columns on groww_fills; groww_order_id is relaxed to
nullable because an exported report may not carry an order id). Display-only data; nothing in trading, sizing,
exits or the bot's Brain run reads it. Needs the owner's approval before it reaches main (schema migration).

Revision ID: growwbackfill01
Revises: braindecevid01
Create Date: 2026-12-04 14:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "growwbackfill01"
down_revision: str | None = "braindecevid01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "groww_import_batches",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=False),
        sa.Column("file_name_hash", sa.String(64), nullable=True),
        sa.Column("rows_total", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_new", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_present", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_unresolved", sa.Integer, nullable=False, server_default="0"),
        sa.Column("rows_invalid", sa.Integer, nullable=False, server_default="0"),
        sa.Column("preview_token", sa.String(64), nullable=False),
    )
    op.create_index("ix_groww_import_batches_file_hash", "groww_import_batches", ["file_hash"])
    op.alter_column("groww_fills", "groww_order_id", existing_type=sa.String(64), nullable=True)
    op.add_column("groww_fills", sa.Column("source", sa.String(8), nullable=False, server_default="api"))
    op.add_column(
        "groww_fills", sa.Column("time_known", sa.Boolean, nullable=False, server_default=sa.true())
    )
    op.add_column(
        "groww_fills",
        sa.Column(
            "import_batch_id", sa.Integer, sa.ForeignKey("groww_import_batches.id", ondelete="SET NULL")
        ),
    )
    op.add_column("groww_fills", sa.Column("rec_state", sa.String(12)))
    op.add_column("groww_fills", sa.Column("rec_reason", sa.String(32)))
    op.add_column("groww_fills", sa.Column("rec_brain_decision_id", sa.BigInteger))
    op.add_column("groww_fills", sa.Column("rec_signal_id", sa.BigInteger))


def downgrade() -> None:
    for column in (
        "rec_signal_id",
        "rec_brain_decision_id",
        "rec_reason",
        "rec_state",
        "import_batch_id",
        "time_known",
        "source",
    ):
        op.drop_column("groww_fills", column)
    op.execute("UPDATE groww_fills SET groww_order_id = groww_trade_id WHERE groww_order_id IS NULL")
    op.alter_column("groww_fills", "groww_order_id", existing_type=sa.String(64), nullable=False)
    op.drop_index("ix_groww_import_batches_file_hash", table_name="groww_import_batches")
    op.drop_table("groww_import_batches")
