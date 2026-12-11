"""referral subscription shift history

Revision ID: 0040_referral_sub_shifts
Revises: 0039_referral_event_shifted_subs
"""
import sqlalchemy as sa
from alembic import op

revision = "0040_referral_sub_shifts"
down_revision = "0039_referral_event_shifted_subs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "referral_subscription_shifts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("caused_by_grant_id", sa.Integer(), sa.ForeignKey("referral_subscription_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("grant_id", sa.Integer(), sa.ForeignKey("referral_subscription_grants.id", ondelete="SET NULL"), nullable=True),
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("user_subscriptions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("shift_seconds", sa.Integer(), nullable=False),
        sa.Column("old_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("old_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("new_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("new_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("shift_seconds > 0", name="ck_referral_sub_shift_positive"),
    )
    op.create_index("ix_referral_subscription_shifts_caused_by_grant_id", "referral_subscription_shifts", ["caused_by_grant_id"])
    op.create_index("ix_referral_subscription_shifts_grant_id", "referral_subscription_shifts", ["grant_id"])


def downgrade() -> None:
    op.drop_index("ix_referral_subscription_shifts_grant_id", table_name="referral_subscription_shifts")
    op.drop_index("ix_referral_subscription_shifts_caused_by_grant_id", table_name="referral_subscription_shifts")
    op.drop_table("referral_subscription_shifts")
