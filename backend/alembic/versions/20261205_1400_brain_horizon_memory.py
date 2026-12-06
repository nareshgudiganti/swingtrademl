"""Memory and evidence per horizon (#697 L4)

Additive only: one new table, brain_horizon_experience, and two new nullable columns on
brain_horizon_decisions (memory, score_evidence). No existing row changes, and the experiment's
brain_experience table is not touched. Both are written only while BRAIN_MULTI_HORIZON is on (default off).

Rollback: switch BRAIN_MULTI_HORIZON off first. `alembic downgrade pospolicy01` drops the new table and the two
columns, nothing else. Code from before this revision runs unchanged with them left in place.

Revision ID: brainhzmem01
Revises: pospolicy01
Create Date: 2026-12-05 14:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "brainhzmem01"
down_revision: str | None = "pospolicy01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "brain_horizon_experience"
DECISIONS = "brain_horizon_decisions"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("horizon_days", sa.SmallInteger, nullable=False),
        sa.Column("target_pct", sa.Float, nullable=False),
        sa.Column("stop_pct", sa.Float, nullable=False),
        sa.Column("market", sa.String(32), nullable=False),
        sa.Column("stock", sa.String(16), nullable=False),
        sa.Column("trend", sa.String(16), nullable=False),
        sa.Column("vol", sa.String(16), nullable=False),
        sa.Column("outcome", sa.String(8), nullable=False),
        sa.Column("exit_return", sa.Float, nullable=False),
        sa.Column("days", sa.Integer, nullable=False),
        sa.Column("outcome_day", sa.Date, nullable=False),
        sa.Column("path_day", sa.Date, nullable=False),
        sa.Column("path", postgresql.JSONB, nullable=False),
        sa.UniqueConstraint("symbol", "day", "horizon_days", name="uq_brain_horizon_experience"),
        sa.CheckConstraint("horizon_days IN (5, 10, 15)", name=op.f("ck_brain_horizon_experience_horizon")),
    )
    op.create_index("ix_brain_horizon_experience_known", TABLE, ["horizon_days", "outcome_day"])
    op.add_column(DECISIONS, sa.Column("memory", postgresql.JSONB))
    op.add_column(DECISIONS, sa.Column("score_evidence", postgresql.JSONB))


def downgrade() -> None:
    op.drop_column(DECISIONS, "score_evidence")
    op.drop_column(DECISIONS, "memory")
    op.drop_table(TABLE)
