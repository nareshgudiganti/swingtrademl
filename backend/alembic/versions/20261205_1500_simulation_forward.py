"""Feature 5 daily forward observation (#284): run settings, inputs, decisions, job days, checks, reviews.

Six new tables, nothing else changes. No user id; the only foreign key is to the securities master.

Revision ID: forward01
Revises: brainhzmem01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "forward01"
down_revision: str | None = "brainhzmem01"
branch_labels = None
depends_on = None

TABLES = ("sim_forward_runs", "sim_inputs", "sim_decisions", "sim_job_days", "sim_checks", "sim_reviews")


def _id():
    return sa.Column("id", sa.BigInteger(), primary_key=True)


def _run_day():
    return (
        sa.Column("run_key", sa.String(64), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
    )


def _stamp(name="created_at"):
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _security():
    return sa.Column(
        "security_id", sa.BigInteger(), sa.ForeignKey("securities.id", ondelete="RESTRICT"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "sim_forward_runs",
        sa.Column("run_key", sa.String(64), primary_key=True),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        _stamp(),
    )
    op.create_table(
        "sim_inputs",
        _id(),
        *_run_day(),
        _security(),
        sa.Column("open", sa.Float(), nullable=False),
        sa.Column("high", sa.Float(), nullable=False),
        sa.Column("low", sa.Float(), nullable=False),
        sa.Column("close", sa.Float(), nullable=False),
        _stamp(),
        sa.UniqueConstraint("run_key", "session_date", "security_id", name="uq_sim_inputs_key"),
    )
    op.create_table(
        "sim_decisions",
        _id(),
        *_run_day(),
        sa.Column("scope", sa.String(24), nullable=False),
        _security(),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("sector", sa.String(64)),
        sa.Column("block_reason", sa.Text()),
        sa.Column("rule_ref", sa.String(64)),
        sa.Column("prediction_id", sa.BigInteger()),
        sa.Column("provenance", sa.String(24)),
        _stamp(),
        sa.UniqueConstraint("run_key", "session_date", "scope", "security_id", name="uq_sim_decisions_key"),
    )
    op.create_table(
        "sim_job_days",
        _id(),
        *_run_day(),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reason", sa.Text(), server_default="", nullable=False),
        sa.Column("market_mode", sa.String(24)),
        sa.Column("mode_source", sa.String(12), server_default="unknown", nullable=False),
        sa.Column("runtime_s", sa.Float()),
        sa.Column("data", JSONB()),
        _stamp("updated_at"),
        sa.UniqueConstraint("run_key", "session_date", name="uq_sim_job_days_key"),
        sa.CheckConstraint(
            "status IN ('complete','late','incomplete','failed')", name="ck_sim_job_days_status"
        ),
    )
    op.create_table(
        "sim_checks",
        _id(),
        *_run_day(),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("component", sa.String(32), nullable=False),
        sa.Column("expected", sa.Text(), nullable=False),
        sa.Column("actual", sa.Text(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        _stamp(),
        sa.UniqueConstraint("run_key", "session_date", "name", name="uq_sim_checks_key"),
    )
    op.create_table(
        "sim_reviews",
        _id(),
        *_run_day(),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("comment", sa.Text(), server_default="", nullable=False),
        sa.Column("issue_ref", sa.String(128), server_default="", nullable=False),
        _stamp("updated_at"),
        sa.UniqueConstraint("run_key", "session_date", name="uq_sim_reviews_key"),
        sa.CheckConstraint(
            "status IN ('not_reviewed','reviewed','issue','follow_up')", name="ck_sim_reviews_status"
        ),
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
