# ruff: noqa: E501 (long plain-English docstring)
"""scan_attempts: the permanent record of each 15:45 scan attempt (V2-M01-T03 S3).

One new table; no existing table is touched and nothing is backfilled. Add-only: a database trigger refuses UPDATE,
DELETE and TRUNCATE (the same rule as `scan_runs`). Plain table, no horizon column. Kept permanently; its size is shown
in the daily server check. Downgrade drops the triggers, the table (and the history in it) and the function.

NEEDS THE OWNER'S APPROVAL BEFORE MERGE (schema change).

Revision ID: scanatt01
Revises: capreg01
Create Date: 2026-12-24 12:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "scanatt01"
down_revision: str | None = "capreg01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = [
    """
    CREATE TABLE scan_attempts (
        id                    BIGSERIAL    NOT NULL,
        target_session        DATE         NOT NULL,
        scan_key              VARCHAR(64)  NOT NULL,
        triggered_by          VARCHAR(16)  NOT NULL,
        attempt_no            INTEGER,
        state                 VARCHAR(16)  NOT NULL,
        started_at            TIMESTAMPTZ,
        recorded_at           TIMESTAMPTZ  NOT NULL DEFAULT now(),
        strategies            JSON,
        universe_count        INTEGER,
        settings_hash         VARCHAR(64),
        app_commit            VARCHAR(12),
        prices_ready          BOOLEAN,
        waiting_reason        TEXT,
        error_kind            VARCHAR(80),
        strategies_run        INTEGER,
        instruments_evaluated INTEGER,
        signals_generated     INTEGER,
        buys                  INTEGER,
        exits                 INTEGER,
        executed              INTEGER,
        error_count           INTEGER,
        skipped               JSON,
        CONSTRAINT pk_scan_attempts PRIMARY KEY (id),
        CONSTRAINT ck_scan_attempts_state CHECK (
            state IN ('waiting', 'running', 'partial', 'complete', 'gave_up', 'interrupted', 'error'))
    )
    """,
    "CREATE INDEX ix_scan_attempts_session ON scan_attempts (target_session, id)",
    """
    CREATE OR REPLACE FUNCTION scan_attempts_append_only() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP;
    END;
    $$ LANGUAGE plpgsql
    """,
    "CREATE TRIGGER trg_scan_attempts_no_update   BEFORE UPDATE   ON scan_attempts FOR EACH ROW       EXECUTE FUNCTION scan_attempts_append_only()",
    "CREATE TRIGGER trg_scan_attempts_no_delete   BEFORE DELETE   ON scan_attempts FOR EACH ROW       EXECUTE FUNCTION scan_attempts_append_only()",
    "CREATE TRIGGER trg_scan_attempts_no_truncate BEFORE TRUNCATE ON scan_attempts FOR EACH STATEMENT EXECUTE FUNCTION scan_attempts_append_only()",
]

DOWNGRADE_SQL = [
    "DROP TRIGGER IF EXISTS trg_scan_attempts_no_truncate ON scan_attempts",
    "DROP TRIGGER IF EXISTS trg_scan_attempts_no_delete ON scan_attempts",
    "DROP TRIGGER IF EXISTS trg_scan_attempts_no_update ON scan_attempts",
    "DROP TABLE scan_attempts",
    "DROP FUNCTION IF EXISTS scan_attempts_append_only()",
]


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
