# ruff: noqa: E501 (long lines)
"""Simulation provenance: model, policy and market-mode source per run, day and row, plus the Brain's day (#284 G10)

Owner-approved on 4 Dec 2026 for LOCAL development and testing only (applying it anywhere else needs its own approval).

Additive only. No table is dropped and no existing row is rewritten:

- `sim_runs` gets nullable run metadata: policy version, prediction horizon, holding period, the named model's id /
  name / version / role / training end, the run kind (historical | forward), its limitations and its market-mode
  source and provenance counts.
- `sim_days` gets `market_mode_source` ('recorded' | 'derived' | 'unknown' | '', default '').
- `sim_fills`, `sim_exits`, `sim_blocks` get a nullable `prediction_id` (NO foreign key: research isolation, and
  predictions may be pruned) and a nullable `provenance` class; `sim_blocks` also gets `cause`
  ('brain_word' | 'risk_gate' | 'account_rule' | '', default ''). Each trace check is replaced by one that also lets a
  non-momentum row cite a stored prediction instead of a horizon record (exactly one of the two), and a row that cites
  a prediction must name its provenance class.
- `sim_days`, `sim_fills`, `sim_exits`, `sim_blocks`, `sim_marks` get `created_at`. Rows stored before this migration
  keep NULL there (their creation time is unknown and is never invented); every new row gets the database's now().
- New table `sim_brain_days`: the replayed Brain's banner, market-mode source, approved / held-back ideas and dropped
  modules for one Brain-filtered portfolio and session.

Migration chain: sits on `growwfills01`, the head of origin/main on 4 Dec 2026. Another open PR adds `braindecevid01`,
also on `growwfills01`; whichever of the two merges second must re-point its `down_revision` at the other's revision.

Revision ID: simulation03
Revises: growwfills01
Create Date: 2026-12-04 13:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "simulation03"
down_revision: str | None = "growwfills01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROW_TABLES = ("sim_fills", "sim_exits", "sim_blocks")
STAMPED = ("sim_days", "sim_fills", "sim_exits", "sim_blocks", "sim_marks")
OLD_TRACE = (
    "(policy = 'momentum' AND rule_ref IS NOT NULL) "
    "OR (policy <> 'momentum' AND horizon_record_id IS NOT NULL AND rule_ref IS NULL)"
)
NEW_TRACE = (
    "(policy = 'momentum' AND rule_ref IS NOT NULL AND prediction_id IS NULL) "
    "OR (policy <> 'momentum' AND rule_ref IS NULL "
    "AND (horizon_record_id IS NOT NULL) <> (prediction_id IS NOT NULL))"
)
PROVENANCE_CHECK = (
    "provenance IS NULL OR provenance IN "
    "('original_stored','unverified','post_training_replay','reconstructed','forward_paper')"
)
MODE_SOURCE_CHECK = "IN ('recorded','derived','unknown','')"


def _stamp(table: str) -> None:
    """Add `created_at`: NULL for the rows already there (unknown), now() for every row added afterwards."""
    op.add_column(table, sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column(table, "created_at", server_default=sa.text("now()"))


def upgrade() -> None:
    # --- the run row: which policy, model and window kind made it, and what it could not do
    op.add_column("sim_runs", sa.Column("policy_version", sa.String(32), nullable=True))
    op.add_column("sim_runs", sa.Column("prediction_horizon_days", sa.SmallInteger, nullable=True))
    op.add_column("sim_runs", sa.Column("holding_period_sessions", sa.SmallInteger, nullable=True))
    op.add_column(
        "sim_runs", sa.Column("model_id", sa.BigInteger, nullable=True)
    )  # no FK: research isolation
    op.add_column("sim_runs", sa.Column("model_name", sa.String(128), nullable=True))
    op.add_column("sim_runs", sa.Column("model_version", sa.String(32), nullable=True))
    op.add_column("sim_runs", sa.Column("model_role", sa.String(8), nullable=True))
    op.add_column("sim_runs", sa.Column("model_train_end", sa.Date, nullable=True))
    op.add_column("sim_runs", sa.Column("run_kind", sa.String(12), nullable=True))
    op.add_column("sim_runs", sa.Column("limitations", JSONB, nullable=True))
    op.add_column("sim_runs", sa.Column("mode_source_counts", JSONB, nullable=True))
    op.add_column("sim_runs", sa.Column("provenance_counts", JSONB, nullable=True))
    op.create_check_constraint(
        "ck_sim_runs_run_kind",
        "sim_runs",
        sa.text("run_kind IS NULL OR run_kind IN ('historical','forward')"),
    )

    # --- where each day's market mode came from
    op.add_column(
        "sim_days", sa.Column("market_mode_source", sa.String(12), nullable=False, server_default="")
    )
    op.create_check_constraint(
        "ck_sim_days_mode_source", "sim_days", sa.text(f"market_mode_source {MODE_SOURCE_CHECK}")
    )

    # --- each decision row: the stored prediction it came from, its provenance class, and (blocks) the cause
    for table in ROW_TABLES:
        op.add_column(table, sa.Column("prediction_id", sa.BigInteger, nullable=True))  # no FK on purpose
        op.add_column(table, sa.Column("provenance", sa.String(24), nullable=True))
        op.create_check_constraint(f"ck_{table}_provenance", table, sa.text(PROVENANCE_CHECK))
        op.create_check_constraint(
            f"ck_{table}_prediction_provenance",
            table,
            sa.text("prediction_id IS NULL OR provenance IS NOT NULL"),
        )
        op.drop_constraint(f"ck_{table}_trace", table, type_="check")
        op.create_check_constraint(f"ck_{table}_trace", table, sa.text(NEW_TRACE))
    op.add_column("sim_blocks", sa.Column("cause", sa.String(12), nullable=False, server_default=""))
    op.create_check_constraint(
        "ck_sim_blocks_cause", "sim_blocks", sa.text("cause IN ('brain_word','risk_gate','account_rule','')")
    )

    for table in STAMPED:
        _stamp(table)

    # --- the replayed Brain's day, per Brain-filtered portfolio and session
    op.create_table(
        "sim_brain_days",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "portfolio_id",
            sa.BigInteger,
            sa.ForeignKey("sim_portfolios.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("session_date", sa.Date, nullable=False),
        sa.Column("banner", sa.String(24), nullable=False),
        sa.Column("mode_source", sa.String(12), nullable=False, server_default=""),
        sa.Column("approved", JSONB, nullable=False),
        sa.Column("held_back", JSONB, nullable=False),
        sa.Column("dropped", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("portfolio_id", "session_date", name="uq_sim_brain_days_key"),
        sa.CheckConstraint(f"mode_source {MODE_SOURCE_CHECK}", name="ck_sim_brain_days_mode_source"),
    )


def downgrade() -> None:
    # Everything here is new in this migration. Dropping it loses the provenance, prediction ids, block causes, Brain
    # days and creation times of any rows stored since; export them first if they are still wanted. Restoring the old
    # trace check fails while a non-momentum row cites only a prediction: delete or export those rows first.
    op.drop_table("sim_brain_days")
    for table in reversed(STAMPED):
        op.drop_column(table, "created_at")
    op.drop_constraint("ck_sim_blocks_cause", "sim_blocks", type_="check")
    op.drop_column("sim_blocks", "cause")
    for table in reversed(ROW_TABLES):
        op.drop_constraint(f"ck_{table}_trace", table, type_="check")
        op.drop_constraint(f"ck_{table}_prediction_provenance", table, type_="check")
        op.drop_constraint(f"ck_{table}_provenance", table, type_="check")
        op.drop_column(table, "provenance")
        op.drop_column(table, "prediction_id")
        op.create_check_constraint(f"ck_{table}_trace", table, sa.text(OLD_TRACE))
    op.drop_constraint("ck_sim_days_mode_source", "sim_days", type_="check")
    op.drop_column("sim_days", "market_mode_source")
    op.drop_constraint("ck_sim_runs_run_kind", "sim_runs", type_="check")
    for column in (
        "provenance_counts",
        "mode_source_counts",
        "limitations",
        "run_kind",
        "model_train_end",
        "model_role",
        "model_version",
        "model_name",
        "model_id",
        "holding_period_sessions",
        "prediction_horizon_days",
        "policy_version",
    ):
        op.drop_column("sim_runs", column)
