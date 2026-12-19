"""affiliate: optionally let a customer's own referral code bring in more than one friend

Adds one switch to affiliate_settings. It defaults to OFF for every existing row, so nothing changes until
management turns it on: a customer's code keeps working for one friend only, as before.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "affiliate_settings",
        sa.Column("reusable_customer_codes", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("affiliate_settings", "reusable_customer_codes")
