"""Add Stripe billing columns to users."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0003_stripe_billing"
down_revision = "0002_session_revocation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("stripe_customer_id", sa.String(length=255), nullable=True))
    op.create_unique_constraint("uq_users_stripe_customer_id", "users", ["stripe_customer_id"])
    op.add_column(
        "users", sa.Column("stripe_subscription_id", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "users", sa.Column("stripe_subscription_status", sa.String(length=40), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("users", "stripe_subscription_status")
    op.drop_column("users", "stripe_subscription_id")
    op.drop_constraint("uq_users_stripe_customer_id", "users", type_="unique")
    op.drop_column("users", "stripe_customer_id")
