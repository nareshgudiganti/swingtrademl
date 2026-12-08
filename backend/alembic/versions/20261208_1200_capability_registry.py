"""Capability registry (#335): admin overrides and per-plan grants.

Two new tables, both empty, nothing existing changes. An empty table means "inherit", so every answer stays
what it is today until the owner changes something in Admin.

NEEDS THE OWNER'S APPROVAL BEFORE MERGE (schema change).

Revision ID: capreg01
Revises: forward01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "capreg01"
down_revision: str | None = "forward01"
branch_labels = None
depends_on = None


def _who_and_when():
    return (
        sa.Column("reason", sa.String(200), nullable=True),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )


def upgrade() -> None:
    op.create_table(
        "capability_overrides",
        sa.Column("capability_id", sa.String(64), primary_key=True),
        sa.Column("state", sa.String(8), nullable=False),
        *_who_and_when(),
        sa.CheckConstraint("state = 'off'", name="ck_capability_overrides_state"),
    )
    op.create_table(
        "plan_capabilities",
        sa.Column("plan_key", sa.String(16), primary_key=True),
        sa.Column("capability_id", sa.String(64), primary_key=True),
        sa.Column("allowed", sa.Boolean(), nullable=False),
        *_who_and_when(),
    )


def downgrade() -> None:
    op.drop_table("plan_capabilities")
    op.drop_table("capability_overrides")
