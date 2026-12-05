"""Position policy identity (#697 L5): one new table, position_policies

Additive only: no existing table, column or row changes, and nothing is backfilled. The only writer is
services/position_policy.py, when a position is opened. No trading code reads the table.

Compatibility: older code does not know the table and runs unchanged with it in place. New code on a database
without the table still books positions (the record is written in a savepoint and only logs a warning).
Deleting a position deletes its record (cascade).

Rollback: deploy the older code and leave the table. `alembic downgrade brainhzout01` drops the table and the
identity records in it, nothing else; they cannot be rebuilt.

Revision ID: pospolicy01
Revises: brainhzout01
Create Date: 2026-12-05 13:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "pospolicy01"
down_revision: str | None = "brainhzout01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "position_policies"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("position_id", sa.BigInteger, nullable=False, autoincrement=False),
        sa.Column("strategy_type", sa.String(32), nullable=False),
        sa.Column("exit_owner", sa.String(8), nullable=False),
        sa.Column("signal_id", sa.BigInteger),
        sa.Column("brain_run_id", sa.String(40)),
        sa.Column("brain_decision_id", sa.BigInteger),
        sa.Column("evidence_class", sa.String(24)),
        sa.Column("model_id", sa.Integer),
        sa.Column("model_name", sa.String(128)),
        sa.Column("model_version", sa.String(64)),
        sa.Column("score_horizon_days", sa.SmallInteger),
        sa.Column("plan_horizon_days", sa.SmallInteger),
        sa.Column("plan_policy_code", sa.String(32)),
        sa.Column("stop_price", sa.Float),
        sa.Column("target_price", sa.Float),
        sa.Column("scale_out_at_pct", sa.Float),
        sa.Column("scale_out_fraction", sa.Float, nullable=False),
        sa.Column("time_stop_days", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("position_id", name="pk_position_policies"),
        sa.ForeignKeyConstraint(
            ["position_id"],
            ["positions.id"],
            ondelete="CASCADE",
            name="fk_position_policies_position_id_positions",
        ),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
