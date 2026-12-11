"""FREE plan management: configurable FREE subscription plan + user plan event history

- subscription_plans: practice_weekly/monthly_limit, writing_ai_limit, speaking_ai_limit; exam_limit NULLABLE.
- FREE qatori seed qilinadi (agar yo'q bo'lsa), joriy samarali qiymatlardan: ko'nikmalar (tier_skill_access
  yoki standart), oylik AI pool (tier_ai_limits yoki 0), practice limit (tier_practice_limits yoki NULL = cheklanmagan
  — status quo), exam_limit NULL (status quo). Mavjud foydalanuvchilar kirishi o'zgarmaydi.
- user_plan_events: admin tarif o'zgartirish tarixi.

Revision ID: 0041_free_plan_management
Revises: 0040_referral_sub_shifts
"""
import json

import sqlalchemy as sa
from alembic import op

revision = "0041_free_plan_management"
down_revision = "0040_referral_sub_shifts"
branch_labels = None
depends_on = None

DEFAULT_FREE_SKILLS = ["READING", "LISTENING", "WRITING"]


def _legacy(bind, insp, table: str, sql: str):
    if not insp.has_table(table):
        return []
    return bind.execute(sa.text(sql)).fetchall()


def upgrade() -> None:
    with op.batch_alter_table("subscription_plans") as batch:
        batch.add_column(sa.Column("practice_weekly_limit", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("practice_monthly_limit", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("writing_ai_limit", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("speaking_ai_limit", sa.Integer(), nullable=True))
        batch.alter_column("exam_limit", existing_type=sa.Integer(), nullable=True, existing_server_default="0")

    op.create_table(
        "user_plan_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("admin_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("subscription_plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("plan_name", sa.String(100), nullable=True),
        sa.Column("duration_days", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("action IN ('assign_plan', 'assign_free')", name="ck_user_plan_event_action"),
    )
    op.create_index("ix_user_plan_events_user_id", "user_plan_events", ["user_id"])

    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = bind.execute(sa.text("SELECT id FROM subscription_plans WHERE tier = 'FREE' LIMIT 1")).first()
    if existing is not None:
        return

    skills_rows = _legacy(bind, insp, "tier_skill_access",
                          "SELECT skill FROM tier_skill_access WHERE tier = 'FREE' AND enabled = 1")
    skills = [r[0].upper() for r in skills_rows] if skills_rows else list(DEFAULT_FREE_SKILLS)

    ai_rows = _legacy(bind, insp, "tier_ai_limits",
                      "SELECT monthly_limit FROM tier_ai_limits WHERE tier = 'FREE' LIMIT 1")
    ai_limit = int(ai_rows[0][0] or 0) if ai_rows else 0

    prac_rows = _legacy(bind, insp, "tier_practice_limits",
                        "SELECT weekly_limit, monthly_limit FROM tier_practice_limits WHERE tier = 'FREE' LIMIT 1")
    weekly, monthly = (prac_rows[0][0], prac_rows[0][1]) if prac_rows else (None, None)

    name = "FREE"
    if bind.execute(sa.text("SELECT 1 FROM subscription_plans WHERE name = :n"), {"n": name}).first():
        name = "FREE (tizim)"

    bind.execute(
        sa.text(
            "INSERT INTO subscription_plans (name, description, price, duration_days, tier, ai_limit, exam_limit, "
            "included_skills, ai_enabled, discount_percent, is_active, practice_weekly_limit, "
            "practice_monthly_limit, writing_ai_limit, speaking_ai_limit) "
            "VALUES (:name, NULL, 0, 0, 'FREE', :ai_limit, NULL, :skills, :ai_enabled, 0, 1, :weekly, :monthly, NULL, NULL)"
        ),
        {
            "name": name, "ai_limit": ai_limit, "skills": json.dumps(skills),
            "ai_enabled": 1 if ai_limit > 0 else 0, "weekly": weekly, "monthly": monthly,
        },
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM subscription_plans WHERE tier = 'FREE'"))
    op.drop_index("ix_user_plan_events_user_id", table_name="user_plan_events")
    op.drop_table("user_plan_events")
    with op.batch_alter_table("subscription_plans") as batch:
        batch.drop_column("speaking_ai_limit")
        batch.drop_column("writing_ai_limit")
        batch.drop_column("practice_monthly_limit")
        batch.drop_column("practice_weekly_limit")
        batch.alter_column("exam_limit", existing_type=sa.Integer(), nullable=False, existing_server_default="0")
