"""Company filings: make sure the company_filing_* tables exist, and carry over rows from the old names

Why: revision f9c3o7m1p5n2 first created `company_announcements` / `company_shareholdings` and was then
edited in place to create `company_filing_announcements` / `company_filing_shareholdings`. A database that had
already run the first version (production) never re-runs it, so it has only the old tables while the code
reads the new ones (psycopg UndefinedTable, surfaced as ProgrammingError in the `company_filings` job; #420).

This revision, in one transaction:
- creates each new table only if it is missing, exactly as f9c3o7m1p5n2 / the models define it;
- copies every row of an old table that exists into its new table (natural keys, ON CONFLICT DO NOTHING, so a
  second run adds nothing);
- never drops, renames or changes an old table.

Downgrade does nothing: it never drops, empties or changes any table. Identical rows cannot prove that this
revision created a replacement table (both may have existed before), and a check followed by a DROP can race
the filings worker. Leftover tables are harmless; nothing is ever deleted by reverting this revision.

Revision ID: cofilings01
Revises: growwreview01
Create Date: 2026-11-22 10:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "cofilings01"
down_revision: str | None = "growwreview01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_ANNOUNCEMENTS = "company_filing_announcements"
NEW_SHAREHOLDINGS = "company_filing_shareholdings"
OLD_ANNOUNCEMENTS = "company_announcements"
OLD_SHAREHOLDINGS = "company_shareholdings"

ANNOUNCEMENT_COLUMNS = (
    "symbol",
    "source",
    "seq_id",
    "announced_at",
    "category",
    "summary",
    "attachment_url",
    "created_at",
    "updated_at",
)
SHAREHOLDING_COLUMNS = (
    "symbol",
    "source",
    "as_of",
    "filed_on",
    "promoter_pct",
    "public_pct",
    "created_at",
    "updated_at",
)


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _announcements_table(metadata: sa.MetaData) -> sa.Table:
    return sa.Table(
        NEW_ANNOUNCEMENTS,
        metadata,
        sa.Column("id", sa.BigInteger()),
        sa.PrimaryKeyConstraint("id", name="pk_company_filing_announcements"),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("seq_id", sa.String(40), nullable=False),
        sa.Column("announced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("category", sa.String(160), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("attachment_url", sa.String(400), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("source", "seq_id", name="uq_company_filing_announcement"),
        sa.Index("ix_company_filing_announcements_symbol", "symbol"),
        sa.Index("ix_company_filing_announcements_announced_at", "announced_at"),
    )


def _shareholdings_table(metadata: sa.MetaData) -> sa.Table:
    return sa.Table(
        NEW_SHAREHOLDINGS,
        metadata,
        sa.Column("id", sa.BigInteger()),
        sa.PrimaryKeyConstraint("id", name="pk_company_filing_shareholdings"),
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("filed_on", sa.Date(), nullable=False),
        sa.Column("promoter_pct", sa.Float(), nullable=False),
        sa.Column("public_pct", sa.Float(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("symbol", "source", "as_of", name="uq_company_filing_shareholding"),
        sa.Index("ix_company_filing_shareholdings_symbol", "symbol"),
        sa.Index("ix_company_filing_shareholdings_as_of", "as_of"),
    )


#: The kind of value each legacy column holds. A table is legacy only when every column below exists with a
#: value of this kind (varchar and text count as the same kind, as do integer widths).
ANNOUNCEMENT_KINDS = {
    "symbol": "text",
    "source": "text",
    "seq_id": "text",
    "announced_at": "timestamptz",
    "category": "text",
    "summary": "text",
    "attachment_url": "text",
    "created_at": "timestamptz",
    "updated_at": "timestamptz",
}
SHAREHOLDING_KINDS = {
    "symbol": "text",
    "source": "text",
    "as_of": "date",
    "filed_on": "date",
    "promoter_pct": "float",
    "public_pct": "float",
    "created_at": "timestamptz",
    "updated_at": "timestamptz",
}
STAMPS = ("created_at", "updated_at")
ANNOUNCEMENT_NULLABLE = ("attachment_url",)


def _kind_of(db_type: str) -> str | None:
    t = db_type.lower()
    if t == "text" or t.startswith("character varying"):
        return "text"
    if t == "timestamp with time zone":
        return "timestamptz"
    if t == "date":
        return "date"
    if t in ("double precision", "real") or t.startswith("numeric"):
        return "float"
    if t in ("bigint", "integer", "smallint"):
        return "int"
    return None


def _is_legacy(conn, table: str, kinds: dict[str, str]) -> bool:
    """A legacy filings table is an ORDINARY table in the CURRENT schema with every required column (of the
    right kind) plus id. Anything else that merely shares the name (no such name, other columns, a view, a
    materialized view, a foreign or partitioned table, a table in another schema) is never copied from,
    dropped or changed."""
    rows = conn.execute(
        sa.text(
            "SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
            "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND c.relname = :t AND c.relkind = 'r' "
            "AND a.attnum > 0 AND NOT a.attisdropped"
        ),
        {"t": table},
    ).all()
    have = {name: _kind_of(db_type) for name, db_type in rows}
    return have.get("id") == "int" and all(have.get(col) == kind for col, kind in kinds.items())


def _copy(
    conn, old: str, new: str, kinds: dict[str, str], key: Sequence[str], nullable: Sequence[str] = ()
) -> None:
    """Copy every legacy row whose natural key is not already in `new`; a row already there always wins
    (ON CONFLICT DO NOTHING, oldest legacy row first), so running it again adds nothing. A legacy row
    missing a value the new table requires is skipped rather than aborting the upgrade; a missing
    timestamp becomes now()."""
    cols = ", ".join(kinds)
    select = ", ".join(f"COALESCE({c}, now())" if c in STAMPS else c for c in kinds)
    required = " AND ".join(f"{c} IS NOT NULL" for c in kinds if c not in STAMPS and c not in nullable)
    # fixed table and column names, no user input
    conn.execute(
        sa.text(
            f"INSERT INTO {new} ({cols}) SELECT {select} FROM {old} WHERE {required} "
            f"ORDER BY id ON CONFLICT ({', '.join(key)}) DO NOTHING"
        )
    )


def upgrade_connection(conn) -> None:
    """The whole upgrade on one connection (also called by the tests, inside a rolled-back transaction)."""
    insp = sa.inspect(conn)
    existing = set(insp.get_table_names())
    metadata = sa.MetaData()
    to_create = []
    if NEW_ANNOUNCEMENTS not in existing:
        to_create.append(_announcements_table(metadata))
    if NEW_SHAREHOLDINGS not in existing:
        to_create.append(_shareholdings_table(metadata))
    if to_create:
        metadata.create_all(conn, tables=to_create)
    if _is_legacy(conn, OLD_ANNOUNCEMENTS, ANNOUNCEMENT_KINDS):
        key = ("source", "seq_id")
        _copy(conn, OLD_ANNOUNCEMENTS, NEW_ANNOUNCEMENTS, ANNOUNCEMENT_KINDS, key, ANNOUNCEMENT_NULLABLE)
    if _is_legacy(conn, OLD_SHAREHOLDINGS, SHAREHOLDING_KINDS):
        key = ("symbol", "source", "as_of")
        _copy(conn, OLD_SHAREHOLDINGS, NEW_SHAREHOLDINGS, SHAREHOLDING_KINDS, key)


def downgrade_connection(conn) -> None:
    """Deliberately does nothing. The replacement tables may have existed before this revision, and the
    filings worker writes to them at any time, so no check can prove that dropping one loses no filings.
    Reverting this revision therefore never drops, empties or changes a table; the leftovers are harmless."""


def upgrade() -> None:
    if context.is_offline_mode():
        raise RuntimeError(
            "cofilings01 looks at the existing tables, so it cannot produce SQL offline (--sql). "
            "Run it against a database."
        )
    upgrade_connection(op.get_bind())


def downgrade() -> None:
    downgrade_connection(op.get_bind())
