# ruff: noqa: E501 (long plain-English docstring)
"""strategy_symbol_snapshots: what version 1's strategies scanned, by day (V2-M01-T07 S3).

One new table, one row per IST day; no existing table is touched and nothing is backfilled. Add-only: a database trigger
refuses UPDATE, DELETE and TRUNCATE (the same rule as `scan_attempts`). Kept permanently (one small row a day).
Downgrade drops the triggers, the table (and the history in it) and the function.

NEEDS THE OWNER'S APPROVAL BEFORE MERGE (schema change).

Revision ID: stratsym01
Revises: scanatt01
Create Date: 2026-12-24 18:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "stratsym01"
down_revision: str | None = "scanatt01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = [
    """
    CREATE TABLE strategy_symbol_snapshots (
        snapshot_date DATE        NOT NULL,
        strategies    JSON        NOT NULL,
        recorded_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT pk_strategy_symbol_snapshots PRIMARY KEY (snapshot_date)
    )
    """,
    """
    CREATE OR REPLACE FUNCTION strategy_symbol_snapshots_append_only() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP;
    END;
    $$ LANGUAGE plpgsql
    """,
    "CREATE TRIGGER trg_strategy_symbol_snapshots_no_update   BEFORE UPDATE   ON strategy_symbol_snapshots FOR EACH ROW       EXECUTE FUNCTION strategy_symbol_snapshots_append_only()",
    "CREATE TRIGGER trg_strategy_symbol_snapshots_no_delete   BEFORE DELETE   ON strategy_symbol_snapshots FOR EACH ROW       EXECUTE FUNCTION strategy_symbol_snapshots_append_only()",
    "CREATE TRIGGER trg_strategy_symbol_snapshots_no_truncate BEFORE TRUNCATE ON strategy_symbol_snapshots FOR EACH STATEMENT EXECUTE FUNCTION strategy_symbol_snapshots_append_only()",
]

DOWNGRADE_SQL = [
    "DROP TRIGGER IF EXISTS trg_strategy_symbol_snapshots_no_truncate ON strategy_symbol_snapshots",
    "DROP TRIGGER IF EXISTS trg_strategy_symbol_snapshots_no_delete ON strategy_symbol_snapshots",
    "DROP TRIGGER IF EXISTS trg_strategy_symbol_snapshots_no_update ON strategy_symbol_snapshots",
    "DROP TABLE strategy_symbol_snapshots",
    "DROP FUNCTION IF EXISTS strategy_symbol_snapshots_append_only()",
]


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
