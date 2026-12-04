# ruff: noqa: E501 (long lines in SQL)
"""Score recipe columns, prediction revision log, frozen evaluated predictions (#616 row 5).

Adds, and changes nothing that exists:
* `score_ledger.recipe_id` (indexed) and `score_ledger.recipe` (jsonb), both nullable. Old rows stay NULL, which
  reads "recipe not recorded" (decision D6). No backfill.
* `prediction_revisions`: append-only log of every different score of the same bar (decision D2, Option R). A
  database trigger refuses UPDATE, DELETE and TRUNCATE. Not a hypertable. Each row carries `horizon_days`
  (copied from the model at write time), so its horizon never depends on the mutable `ml_models` row.
* A trigger on `predictions` that refuses to change probability, predicted_class, price_at_prediction or features
  on a row whose `evaluated_at` is set (decision D2b). The outcome columns can still be written.

Design: docs/superpowers/specs/2026-12-04-616-one-scoring-path-design.md (section 5).
Approval request: docs/approvals/2026-12-04-616-migration-approval.md.
Downgrade drops the triggers, the table, the functions and the two columns.

Revision ID: scorerecipe01
Revises: growwfills01
Create Date: 2026-12-04 13:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "scorerecipe01"
down_revision: str | None = "growwfills01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_SQL = [
    "ALTER TABLE score_ledger ADD COLUMN recipe_id VARCHAR(32)",
    "ALTER TABLE score_ledger ADD COLUMN recipe JSONB",
    "CREATE INDEX ix_score_ledger_recipe_id ON score_ledger (recipe_id)",
    """
    CREATE TABLE prediction_revisions (
        id                  BIGSERIAL PRIMARY KEY,
        model_id            INTEGER     NOT NULL REFERENCES ml_models (id)   ON DELETE RESTRICT,
        instrument_id       INTEGER     NOT NULL REFERENCES instruments (id) ON DELETE RESTRICT,
        ts                  TIMESTAMPTZ NOT NULL,
        revision            INTEGER     NOT NULL,
        predicted_class     INTEGER     NOT NULL,
        probability         DOUBLE PRECISION NOT NULL,
        price_at_prediction DOUBLE PRECISION NOT NULL,
        features            JSON,
        label_kind          VARCHAR(16),
        recipe_id           VARCHAR(32),
        recipe              JSONB,
        scored_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
        supersedes_id       BIGINT REFERENCES prediction_revisions (id) ON DELETE RESTRICT,
        bar_final           BOOLEAN,
        horizon_days        SMALLINT    NOT NULL,
        CONSTRAINT ck_prediction_revisions_revision CHECK (revision >= 1),
        CONSTRAINT ck_prediction_revisions_horizon_days CHECK (horizon_days >= 1)
    )
    """,
    "CREATE UNIQUE INDEX uq_prediction_revisions_key ON prediction_revisions (model_id, instrument_id, ts, revision)",
    "CREATE INDEX ix_prediction_revisions_recipe_id ON prediction_revisions (recipe_id)",
    """
    CREATE OR REPLACE FUNCTION prediction_revisions_append_only() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP;
    END;
    $$ LANGUAGE plpgsql
    """,
    "CREATE TRIGGER trg_prediction_revisions_no_update   BEFORE UPDATE   ON prediction_revisions FOR EACH ROW       EXECUTE FUNCTION prediction_revisions_append_only()",
    "CREATE TRIGGER trg_prediction_revisions_no_delete   BEFORE DELETE   ON prediction_revisions FOR EACH ROW       EXECUTE FUNCTION prediction_revisions_append_only()",
    "CREATE TRIGGER trg_prediction_revisions_no_truncate BEFORE TRUNCATE ON prediction_revisions FOR EACH STATEMENT EXECUTE FUNCTION prediction_revisions_append_only()",
    """
    CREATE OR REPLACE FUNCTION predictions_frozen_once_evaluated() RETURNS trigger AS $$
    BEGIN
        IF OLD.evaluated_at IS NOT NULL AND (
               NEW.probability         IS DISTINCT FROM OLD.probability
            OR NEW.predicted_class     IS DISTINCT FROM OLD.predicted_class
            OR NEW.price_at_prediction IS DISTINCT FROM OLD.price_at_prediction
            OR NEW.features::text      IS DISTINCT FROM OLD.features::text
        ) THEN
            RAISE EXCEPTION 'predictions row % has an outcome: its score cannot be changed', OLD.id;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql
    """,
    "CREATE TRIGGER trg_predictions_frozen_once_evaluated BEFORE UPDATE ON predictions FOR EACH ROW EXECUTE FUNCTION predictions_frozen_once_evaluated()",
]

DOWNGRADE_SQL = [
    "DROP TRIGGER IF EXISTS trg_predictions_frozen_once_evaluated ON predictions",
    "DROP FUNCTION IF EXISTS predictions_frozen_once_evaluated()",
    "DROP TRIGGER IF EXISTS trg_prediction_revisions_no_truncate ON prediction_revisions",
    "DROP TRIGGER IF EXISTS trg_prediction_revisions_no_delete ON prediction_revisions",
    "DROP TRIGGER IF EXISTS trg_prediction_revisions_no_update ON prediction_revisions",
    "DROP TABLE prediction_revisions",
    "DROP FUNCTION IF EXISTS prediction_revisions_append_only()",
    "DROP INDEX IF EXISTS ix_score_ledger_recipe_id",
    "ALTER TABLE score_ledger DROP COLUMN recipe",
    "ALTER TABLE score_ledger DROP COLUMN recipe_id",
]


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
