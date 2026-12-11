"""referral subscription events: record subscriptions shifted by a reversal

Revision ID: 0039_referral_event_shifted_subs
Revises: 0038_referral_subscription_grants
"""
import sqlalchemy as sa
from alembic import op

revision = "0039_referral_event_shifted_subs"
down_revision = "0038_referral_subscription_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("referral_subscription_events") as batch:
        batch.add_column(sa.Column("shifted_subscription_ids", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("referral_subscription_events") as batch:
        batch.drop_column("shifted_subscription_ids")
