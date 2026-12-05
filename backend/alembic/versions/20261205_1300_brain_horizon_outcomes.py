# ruff: noqa: E501 (long plain-English docstring)
"""Per-horizon outcomes (#697 L3): one new table, brain_horizon_outcomes

Additive only: no existing table, column or row changes. Existing writers and readers do not know the table; the
only writer is brain/horizon_outcomes.py and only while BRAIN_MULTI_HORIZON is on (default off).

Rollback: switch BRAIN_MULTI_HORIZON off first (enough on its own). The older code runs unchanged with the table
left in place. `alembic downgrade brainhz01` drops the table and the research results in it, nothing else.

Revision ID: brainhzout01
Revises: brainhz01
Create Date: 2026-12-05 13:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "brainhzout01"
down_revision: str | None = "brainhz01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "brain_horizon_outcomes"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "horizon_decision_id",
            sa.BigInteger,
            sa.ForeignKey(
                "brain_horizon_decisions.id",
                ondelete="CASCADE",
                name="fk_brain_horizon_outcomes_decision",
            ),
            nullable=False,
        ),
        sa.Column("rule_version", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("note", sa.Text),
        sa.Column("input_session", sa.Date, nullable=False),
        sa.Column("entry_session", sa.Date),
        sa.Column("entry_price", sa.Float),
        sa.Column("exit_reason", sa.String(8)),
        sa.Column("exit_session", sa.Date),
        sa.Column("exit_price", sa.Float),
        sa.Column("label", sa.SmallInteger),
        sa.Column("gross_return", sa.Float),
        sa.Column("cost_return", sa.Float),
        sa.Column("net_return", sa.Float),
        sa.Column("graded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("horizon_decision_id", name="uq_brain_horizon_outcome"),
        sa.CheckConstraint(
            "status IN ('complete', 'unmeasurable')", name=op.f("ck_brain_horizon_outcomes_status")
        ),
        sa.CheckConstraint(
            "(status = 'complete') = (net_return IS NOT NULL)",
            name=op.f("ck_brain_horizon_outcomes_result_only_when_complete"),
        ),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
