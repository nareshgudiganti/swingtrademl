# ruff: noqa: E501 (long plain-English docstring)
"""Groww on the security master: nullable security_id on groww_holdings and groww_fills (#715 G1)

Additive only: one nullable bigint column per table (the type of securities.id), a foreign key to securities.id (ON DELETE RESTRICT) and an
index. The reason a row is unresolved is NOT stored: it is worked out when read (services/groww/security.py), so
there is no second column to keep in step.

The migration is DDL only. Existing rows are filled by the idempotent service function `backfill_security_ids`,
which every Groww sync runs first (so prod is filled on the first refresh or 15:35 sync after the deploy). Rules: the ISIN
first (`resolve`), the row's confirmed instrument (token and symbol must agree), and the saved Groww match;
every identifier that answers must name the SAME security, otherwise the row stays NULL (unresolved). No
security, ISIN or alias is created, and no quantity, price, date, sale link or history row is changed. A value
already present is never overwritten. The resolved / unresolved / conflict counts go to the app log.

Downgrade drops the indexes, keys and the two columns (user_watchlist_items.security_id belongs to secid01 and
keeps whatever it holds).

Revision ID: growwsecid01
Revises: simulation03
Create Date: 2026-12-05 10:00:00.000000+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "growwsecid01"
down_revision: str | None = "simulation03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("groww_holdings", "groww_fills")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("security_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            f"fk_{table}_security_id", table, "securities", ["security_id"], ["id"], ondelete="RESTRICT"
        )
        op.create_index(f"ix_{table}_security_id", table, ["security_id"])
    # DDL only (#715 review): the backfill reads through the ORM models at head, which would break a fresh
    # upgrade once a later migration adds a column. It runs instead at the start of every Groww sync
    # (services/groww/sync.py, idempotent, never fails the sync).


def downgrade() -> None:
    for table in TABLES:
        op.drop_index(f"ix_{table}_security_id", table_name=table)
        op.drop_constraint(f"fk_{table}_security_id", table, type_="foreignkey")
        op.drop_column(table, "security_id")
