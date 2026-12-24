# ruff: noqa: E501 (long plain-English docstring)
"""feature_snapshot_history: keep a copy of saved model inputs that a price correction removes (V2-M01-T04 D2).

One new table and two indexes; no existing table is touched and nothing is backfilled. Add-only: a database trigger
refuses UPDATE, DELETE and TRUNCATE (the same rule as `scan_attempts`). No foreign keys. Kept permanently.
Downgrade drops the triggers, the table (and every kept copy in it) and the function.

Schema change approved by the owner for merge on 24 Dec 2026. A deploy is a separate approval.

Revision ID: featsnaphist01
Revises: stratsym01
Create Date: 2026-12-24 21:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "featsnaphist01"
down_revision: str | None = "stratsym01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = [
    """
    CREATE TABLE feature_snapshot_history (
        id                  BIGSERIAL        NOT NULL,
        snapshot_id         BIGINT           NOT NULL,
        symbol              VARCHAR(64)      NOT NULL,
        bar_date            DATE             NOT NULL,
        feature_set_version VARCHAR(16)      NOT NULL,
        run_id              VARCHAR(40),
        close               DOUBLE PRECISION NOT NULL,
        atr_14              DOUBLE PRECISION,
        adv_inr_20          DOUBLE PRECISION,
        features            JSONB            NOT NULL,
        original_created_at TIMESTAMPTZ,
        removed_at          TIMESTAMPTZ      NOT NULL DEFAULT now(),
        reason              VARCHAR(32)      NOT NULL,
        corrected_from      DATE             NOT NULL,
        content_hash        VARCHAR(64)      NOT NULL,
        CONSTRAINT pk_feature_snapshot_history PRIMARY KEY (id)
    )
    """,
    "CREATE INDEX ix_feature_snapshot_history_run ON feature_snapshot_history (run_id, symbol)",
    "CREATE INDEX ix_feature_snapshot_history_symbol ON feature_snapshot_history (symbol, bar_date)",
    """
    CREATE OR REPLACE FUNCTION feature_snapshot_history_append_only() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP;
    END;
    $$ LANGUAGE plpgsql
    """,
    "CREATE TRIGGER trg_feature_snapshot_history_no_update   BEFORE UPDATE   ON feature_snapshot_history FOR EACH ROW       EXECUTE FUNCTION feature_snapshot_history_append_only()",
    "CREATE TRIGGER trg_feature_snapshot_history_no_delete   BEFORE DELETE   ON feature_snapshot_history FOR EACH ROW       EXECUTE FUNCTION feature_snapshot_history_append_only()",
    "CREATE TRIGGER trg_feature_snapshot_history_no_truncate BEFORE TRUNCATE ON feature_snapshot_history FOR EACH STATEMENT EXECUTE FUNCTION feature_snapshot_history_append_only()",
]

DOWNGRADE_SQL = [
    "DROP TRIGGER IF EXISTS trg_feature_snapshot_history_no_truncate ON feature_snapshot_history",
    "DROP TRIGGER IF EXISTS trg_feature_snapshot_history_no_delete ON feature_snapshot_history",
    "DROP TRIGGER IF EXISTS trg_feature_snapshot_history_no_update ON feature_snapshot_history",
    "DROP TABLE feature_snapshot_history",
    "DROP FUNCTION IF EXISTS feature_snapshot_history_append_only()",
]


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
