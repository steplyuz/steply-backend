"""referral subscription grants and reversal events

Referal mukofoti orqali berilgan obuna kunlarini aniq bog'lash va void'da qaytarish uchun:
- referral_subscription_grants: har bir qualified referral -> bergan obuna qatori va oralig'i (snapshot).
- referral_subscription_events: bekor qilish (reversal) tarixi; (grant_id, event_type) UNIQUE.

Revision ID: 0038_referral_subscription_grants
Revises: 0037_tier_ai_limits
"""
import sqlalchemy as sa
from alembic import op

revision = "0038_referral_subscription_grants"
down_revision = "0037_tier_ai_limits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "referral_subscription_grants",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("referral_id", sa.Integer(), sa.ForeignKey("referrals.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("user_subscriptions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("subscription_plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("granted_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("granted_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('active', 'reversed')", name="ck_referral_sub_grant_status"),
        sa.CheckConstraint("granted_end > granted_start", name="ck_referral_sub_grant_window"),
    )
    op.create_index("ix_referral_subscription_grants_user_id", "referral_subscription_grants", ["user_id"])
    op.create_index("ix_referral_subscription_grants_subscription_id", "referral_subscription_grants", ["subscription_id"])
    op.create_index("ix_referral_subscription_grants_status", "referral_subscription_grants", ["status"])

    op.create_table(
        "referral_subscription_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("grant_id", sa.Integer(), sa.ForeignKey("referral_subscription_grants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(16), nullable=False),
        sa.Column("removed_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("subscription_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("grant_id", "event_type", name="uq_referral_sub_event_once"),
        sa.CheckConstraint("event_type IN ('reversal')", name="ck_referral_sub_event_type"),
    )
    op.create_index("ix_referral_subscription_events_grant_id", "referral_subscription_events", ["grant_id"])


def downgrade() -> None:
    op.drop_index("ix_referral_subscription_events_grant_id", table_name="referral_subscription_events")
    op.drop_table("referral_subscription_events")
    op.drop_index("ix_referral_subscription_grants_status", table_name="referral_subscription_grants")
    op.drop_index("ix_referral_subscription_grants_subscription_id", table_name="referral_subscription_grants")
    op.drop_index("ix_referral_subscription_grants_user_id", table_name="referral_subscription_grants")
    op.drop_table("referral_subscription_grants")
