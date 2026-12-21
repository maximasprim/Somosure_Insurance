"""insurers: choose when each one opens (e.g. only for PSV or Third Party quotes)

Adds one nullable column to insurance_providers. NULL (every existing row) means "open for everything", which is how
every insurer behaves today, so nothing changes until staff save a setting for an insurer. The setting is a table of
cover types per vehicle group - see app/services/provider_scope.py.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("insurance_providers", sa.Column("quote_scope", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("insurance_providers", "quote_scope")
