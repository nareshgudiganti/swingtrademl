"""Brain decision evidence (#261 S2, owner-approved 4 Dec 2026): nullable columns + an edit-refusing trigger

Additive only: ten nullable columns on brain_decisions, no backfill (older rows stay NULL = "not recorded").
The trigger refuses any change to an evidence column once it holds a value, so a stored decision's evidence
cannot be rewritten later. Outcome and overrule columns, which are written after the decision, stay editable.

Revision ID: braindecevid01
Revises: scorerecipe01
Create Date: 2026-12-04 15:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "braindecevid01"
down_revision: str | None = "scorerecipe01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (
    ("checks", postgresql.JSONB()),
    ("primary_reason_code", sa.String(40)),
    ("secondary_reason_codes", postgresql.JSONB()),
    ("prediction_id", sa.String(160)),
    ("model_id", sa.Integer()),
    ("model_name", sa.String(128)),
    ("model_version", sa.String(64)),
    ("prediction_horizon_days", sa.SmallInteger()),
    ("input_cutoff", sa.DateTime(timezone=True)),
    ("evidence_version", sa.SmallInteger()),
)

_GUARDS = "\n".join(
    f"    IF OLD.{name} IS NOT NULL AND NEW.{name} IS DISTINCT FROM OLD.{name} THEN\n"
    f"        RAISE EXCEPTION 'brain_decisions.{name} is stored evidence and cannot be changed';\n"
    f"    END IF;"
    for name, _ in COLUMNS
)

FUNCTION = f"""
CREATE OR REPLACE FUNCTION brain_decision_evidence_frozen() RETURNS trigger AS $$
BEGIN
{_GUARDS}
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade() -> None:
    for name, type_ in COLUMNS:
        op.add_column("brain_decisions", sa.Column(name, type_, nullable=True))
    bind = op.get_bind()
    bind.execute(sa.text(FUNCTION))
    bind.execute(
        sa.text(
            "CREATE TRIGGER brain_decision_evidence_frozen BEFORE UPDATE ON brain_decisions "
            "FOR EACH ROW EXECUTE FUNCTION brain_decision_evidence_frozen()"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DROP TRIGGER IF EXISTS brain_decision_evidence_frozen ON brain_decisions"))
    bind.execute(sa.text("DROP FUNCTION IF EXISTS brain_decision_evidence_frozen()"))
    for name, _ in reversed(COLUMNS):
        op.drop_column("brain_decisions", name)
