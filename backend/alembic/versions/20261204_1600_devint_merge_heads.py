"""dev-integration only: join two open PRs that each add a migration on scorerecipe01.

#661 (braindecevid01, Brain decision evidence) and #687 (growwbackfill01, Groww trade backfill) are both open.
This empty merge revision lets the local stack run both. It is NOT for main: when one PR merges first, the
other rebases its down_revision onto it, and this file is dropped from dev-integration.

Revision ID: devintmerge01
Revises: braindecevid01, growwbackfill01
"""

from __future__ import annotations

revision = "devintmerge01"
down_revision = ("braindecevid01", "growwbackfill01")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
