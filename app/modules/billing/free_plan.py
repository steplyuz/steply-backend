"""FREE (obunasiz) tarif siyosati — yagona manba: SubscriptionPlan qatori (tier=FREE).

Qoidalar:
* Obunasi yo'q foydalanuvchilar faol FREE tarif sozlamalaridan foydalanadi.
* FREE qatori yo'q yoki faolsiz bo'lsa — DENY-BY-DEFAULT: hech qanday ko'nikma, AI, amaliyot yoki
  imtihon ochilmaydi (hech qachon cheksiz ruxsat berilmaydi).
* FREE sotuv mahsuloti emas: unga UserSubscription yozilmaydi (grant_subscription rad etadi).
* FREE o'zgarishlari faqat obunasi yo'q foydalanuvchilarga ta'sir qiladi; pullik obunalar tegilmaydi.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.billing.models import SubscriptionPlan, SubscriptionTier, UserSubscription
from app.modules.billing.tier_config import SKILL_NAMES

LIMIT_MAX = 100_000


@dataclass(frozen=True)
class FreePolicy:
    plan_id: Optional[int]
    name: Optional[str]
    active: bool
    skills: frozenset
    ai_limit: int
    writing_ai_limit: Optional[int]
    speaking_ai_limit: Optional[int]
    practice_weekly_limit: Optional[int]
    practice_monthly_limit: Optional[int]
    exam_limit: Optional[int]
    missing: bool = False

    @property
    def deny_all(self) -> bool:
        return not self.active


def _deny(plan_id: Optional[int], name: Optional[str], missing: bool) -> FreePolicy:
    return FreePolicy(
        plan_id=plan_id, name=name, active=False, skills=frozenset(), ai_limit=0,
        writing_ai_limit=0, speaking_ai_limit=0, practice_weekly_limit=0, practice_monthly_limit=0,
        exam_limit=0, missing=missing,
    )


async def get_free_plan_row(db: AsyncSession) -> Optional[SubscriptionPlan]:
    return (await db.execute(
        select(SubscriptionPlan).where(SubscriptionPlan.tier == SubscriptionTier.FREE)
        .order_by(SubscriptionPlan.id).limit(1)
    )).scalars().first()


async def resolve_free_policy(db: AsyncSession) -> FreePolicy:
    row = await get_free_plan_row(db)
    if row is None:
        return _deny(None, None, missing=True)
    if not row.is_active:
        return _deny(row.id, row.name, missing=False)
    skills = frozenset(str(s).upper() for s in (row.included_skills or []) if str(s).upper() in SKILL_NAMES)
    return FreePolicy(
        plan_id=row.id, name=row.name, active=True, skills=skills,
        ai_limit=int(row.ai_limit or 0),
        writing_ai_limit=row.writing_ai_limit, speaking_ai_limit=row.speaking_ai_limit,
        practice_weekly_limit=row.practice_weekly_limit, practice_monthly_limit=row.practice_monthly_limit,
        exam_limit=row.exam_limit,
    )


def ensure_sellable(plan: SubscriptionPlan) -> None:
    """FREE tarif sotuv mahsuloti emas: unga obuna yozib bo'lmaydi."""
    if plan.tier == SubscriptionTier.FREE:
        raise HTTPException(422, "FREE tarif sotilmaydi; u faqat /admin/billing/free-plan orqali sozlanadi")


class FreePlanIn(BaseModel):
    """Admin FREE tarifi konfiguratsiyasi. Barcha maydonlar majburiy (null — aniq 'cheklanmagan' degani)."""

    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = Field(None, max_length=2000)
    is_active: bool
    included_skills: list[str]
    ai_limit: int = Field(..., ge=0, le=LIMIT_MAX, description="Oylik umumiy AI pool (Writing+Speaking)")
    writing_ai_limit: Optional[int] = Field(..., ge=0, le=LIMIT_MAX)
    speaking_ai_limit: Optional[int] = Field(..., ge=0, le=LIMIT_MAX)
    practice_weekly_limit: Optional[int] = Field(..., ge=0, le=LIMIT_MAX)
    practice_monthly_limit: Optional[int] = Field(..., ge=0, le=LIMIT_MAX)
    exam_limit: Optional[int] = Field(..., ge=0, le=LIMIT_MAX)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Nom bo'sh bo'lmasligi kerak")
        return v

    @field_validator("included_skills")
    @classmethod
    def _skills(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for raw in v:
            s = str(raw).strip().upper()
            if s not in SKILL_NAMES:
                raise ValueError(f"Noma'lum ko'nikma: {raw}")
            if s not in out:
                out.append(s)
        return out

    @model_validator(mode="after")
    def _consistent(self):
        if self.practice_weekly_limit is not None and self.practice_monthly_limit is not None:
            if self.practice_weekly_limit > self.practice_monthly_limit:
                raise ValueError("Haftalik limit oylik limitdan katta bo'lishi mumkin emas")
        for label, cap in (("writing_ai_limit", self.writing_ai_limit), ("speaking_ai_limit", self.speaking_ai_limit)):
            if cap is not None and cap > self.ai_limit:
                raise ValueError(f"{label} umumiy AI pool ({self.ai_limit}) dan katta bo'lishi mumkin emas")
        return self


async def upsert_free_plan(db: AsyncSession, payload: FreePlanIn) -> SubscriptionPlan:
    """FREE qatorini yaratadi yoki yangilaydi (singleton). Qulflar va sanalarga tegmaydi."""
    row = await get_free_plan_row(db)
    clash = (await db.execute(
        select(SubscriptionPlan.id).where(SubscriptionPlan.name == payload.name, SubscriptionPlan.tier != SubscriptionTier.FREE)
    )).scalar_one_or_none()
    if clash is not None:
        raise HTTPException(409, "Bu nom boshqa tarif tomonidan band")
    if row is None:
        row = SubscriptionPlan(
            name=payload.name, tier=SubscriptionTier.FREE, price=0, duration_days=0, discount_percent=0,
        )
        db.add(row)
    row.name = payload.name
    row.description = payload.description
    row.is_active = payload.is_active
    row.included_skills = payload.included_skills
    row.ai_enabled = payload.ai_limit > 0
    row.ai_limit = payload.ai_limit
    row.writing_ai_limit = payload.writing_ai_limit
    row.speaking_ai_limit = payload.speaking_ai_limit
    row.practice_weekly_limit = payload.practice_weekly_limit
    row.practice_monthly_limit = payload.practice_monthly_limit
    row.exam_limit = payload.exam_limit
    await db.flush()
    return row


def free_plan_out(row: Optional[SubscriptionPlan], policy: FreePolicy) -> dict:
    if row is None:
        return {"status": "missing", "plan": None, "effective": None}
    return {
        "status": "active" if row.is_active else "inactive",
        "plan": {
            "id": row.id, "name": row.name, "description": row.description, "is_active": row.is_active,
            "included_skills": list(row.included_skills or []), "ai_limit": row.ai_limit,
            "writing_ai_limit": row.writing_ai_limit, "speaking_ai_limit": row.speaking_ai_limit,
            "practice_weekly_limit": row.practice_weekly_limit, "practice_monthly_limit": row.practice_monthly_limit,
            "exam_limit": row.exam_limit,
        },
        "effective": {
            "skills": sorted(policy.skills), "ai_limit": policy.ai_limit,
            "writing_ai_limit": policy.writing_ai_limit, "speaking_ai_limit": policy.speaking_ai_limit,
            "practice_weekly_limit": policy.practice_weekly_limit,
            "practice_monthly_limit": policy.practice_monthly_limit, "exam_limit": policy.exam_limit,
            "deny_all": policy.deny_all,
        },
    }


async def users_on_free_query(db: AsyncSession, limit: int, offset: int):
    """Faol pullik obunasi bo'lmagan foydalanuvchilar (FREE'da)."""
    now = datetime.now(timezone.utc)
    paid_exists = (
        select(UserSubscription.id).where(
            UserSubscription.user_id == User.id,
            UserSubscription.is_active.is_(True),
            UserSubscription.start_date <= now,
            UserSubscription.end_date > now,
        ).exists()
    )
    base = select(User).where(~paid_exists)
    total = int((await db.scalar(select(func.count()).select_from(base.subquery()))) or 0)
    rows = (await db.execute(base.order_by(User.id).limit(limit).offset(offset))).scalars().all()
    return total, rows


async def enforce_exam_limit(db: AsyncSession, user_id) -> None:
    """Oylik to'liq imtihon registratsiyasi limiti.

    Ustuvorlik: individual override (exam) -> faol pullik obuna tarifi -> FREE tarif.
    Parallel so'rovlar: sanashdan oldin foydalanuvchi qatori qulflanadi.

    Pullik tariflarda:
    - exam_limit = 0 yoki NULL: cheklanmagan (orqaga moslik).
    - exam_limit > 0: oylik limit qo'llanadi.

    FREE tarifda:
    - exam_limit = NULL: cheklanmagan.
    - exam_limit = 0: bloklangan (403).
    - exam_limit > 0: oylik limit qo'llanadi.
    """
    from app.modules.billing.entitlements import _month_start_utc, get_active_subscription, lock_user_row
    from app.modules.billing.limit_overrides import override_value
    from app.modules.exams.mock.models import MockRegistration

    await lock_user_row(db, user_id)
    override = await override_value(db, user_id, "exam")
    if override is not None:
        limit, deny = override, False
    else:
        sub = await get_active_subscription(db, user_id)
        if sub is not None:
            # Pullik tarif: exam_limit maydonini o'qib cheklash. 0/NULL = cheklanmagan (orqaga moslik).
            plan = await db.get(SubscriptionPlan, sub.plan_id)
            plan_limit = plan.exam_limit if plan else None
            if plan_limit is None or plan_limit == 0:
                return  # Cheklanmagan
            limit, deny = plan_limit, False
        else:
            # FREE tarif
            policy = await resolve_free_policy(db)
            if policy.exam_limit is None:
                return
            limit, deny = policy.exam_limit, policy.deny_all
    used = int((await db.scalar(select(func.count(MockRegistration.id)).where(
        MockRegistration.user_id == user_id,
        MockRegistration.created_at >= _month_start_utc(),
    ))) or 0)
    if used >= limit:
        if deny:
            raise HTTPException(403, "Bepul tarif faol emas: to'liq imtihonga ro'yxatdan o'tish mumkin emas")
        raise HTTPException(429, f"Bu oy uchun to'liq imtihon limiti ({limit} ta) tugadi")


async def enforce_free_exam_limit(db: AsyncSession, user_id) -> None:
    """Geriga moslik uchun nom; enforce_exam_limit bilan bir xil."""
    await enforce_exam_limit(db, user_id)
