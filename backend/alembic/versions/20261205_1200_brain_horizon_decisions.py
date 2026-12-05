# ruff: noqa: E501 (long plain-English docstring)
"""Per-horizon Brain records (#697 L1): one new table, brain_horizon_decisions

Additive only: no existing table, column or row changes. Existing writers and readers do not know the table; the
only writer is brain/service.py and only while BRAIN_MULTI_HORIZON is on (default off).

Rollback: switch BRAIN_MULTI_HORIZON off first (enough on its own). The older code runs unchanged with the table
left in place. `alembic downgrade growwsecid01` drops the table and the research records in it, nothing else.

Revision ID: brainhz01
Revises: growwsecid01
Create Date: 2026-12-05 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "brainhz01"
down_revision: str | None = "growwsecid01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "brain_horizon_decisions"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "run_id",
            sa.String(40),
            sa.ForeignKey(
                "brain_runs.id", ondelete="CASCADE", name="fk_brain_horizon_decisions_run_id_brain_runs"
            ),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("horizon_days", sa.SmallInteger, nullable=False),
        sa.Column("prediction_id", sa.String(160), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("state_reason", sa.Text, nullable=False),
        sa.Column("word", sa.String(8)),
        sa.Column("reasons", postgresql.JSONB),
        sa.Column("entry_low", sa.Float),
        sa.Column("entry_high", sa.Float),
        sa.Column("target", sa.Float),
        sa.Column("stop", sa.Float),
        sa.Column("evidence_text", sa.Text),
        sa.Column("score_source", sa.String(16)),
        sa.Column("score", sa.Float),
        sa.Column("model_id", sa.Integer),
        sa.Column("model_name", sa.String(128)),
        sa.Column("model_version", sa.String(64)),
        sa.Column("label_kind", sa.String(32)),
        sa.Column("prediction_horizon_days", sa.SmallInteger),
        sa.Column("model_target_pct", sa.Float),
        sa.Column("model_stop_pct", sa.Float),
        sa.Column("policy_code", sa.String(32)),
        sa.Column("target_pct", sa.Float),
        sa.Column("stop_pct", sa.Float),
        sa.Column("half_out_pct", sa.Float),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("run_id", "symbol", "horizon_days", name="uq_brain_horizon_decision"),
        sa.CheckConstraint("horizon_days IN (5, 10, 15)", name=op.f("ck_brain_horizon_decisions_horizon")),
        sa.CheckConstraint(
            "(state = 'decided') = (word IS NOT NULL)",
            name=op.f("ck_brain_horizon_decisions_word_only_when_decided"),
        ),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
