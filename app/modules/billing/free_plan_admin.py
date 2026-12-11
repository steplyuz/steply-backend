"""Admin API: FREE tarifni boshqarish, FREE foydalanuvchilar, foydalanuvchi huquq/kvotalari, tarif tarixi.

Barcha endpointlar faqat ADMIN / SUPER_ADMIN uchun (require_role).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.auth.dependencies import require_role
from app.modules.auth.models import User, UserRole
from app.modules.billing.free_plan import (
    FreePlanIn, ensure_sellable, free_plan_out, get_free_plan_row, resolve_free_policy,
    upsert_free_plan, users_on_free_query,
)
from app.modules.billing.models import AdminAuditLog, SubscriptionPlan, SubscriptionTier, UserPlanEvent, UserSubscription
from app.modules.billing.limit_overrides import (
    KINDS, LIMIT_MAX, create_override, list_overrides, revoke_override, write_audit,
)
from app.modules.billing.review import grant_subscription

ADMIN_ROLES = (UserRole.ADMIN, UserRole.SUPER_ADMIN)

audit_router = APIRouter(prefix="/admin/billing/audit-log", tags=["Admin Audit"])
free_router = APIRouter(prefix="/admin/billing/free-plan", tags=["Admin FREE Plan"])
user_router = APIRouter(prefix="/admin/billing/users", tags=["Admin User Plans"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- FREE plan

@free_router.get("")
async def get_free_plan(db: AsyncSession = Depends(get_db), _: User = Depends(require_role(*ADMIN_ROLES))):
    row = await get_free_plan_row(db)
    policy = await resolve_free_policy(db)
    out = free_plan_out(row, policy)
    out["users_on_free"] = await _count_users_on_free(db)
    return out


@free_router.put("")
async def put_free_plan(
    payload: FreePlanIn,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_role(*ADMIN_ROLES)),
):
    await upsert_free_plan(db, payload)
    await write_audit(db, admin.id, "free_plan_updated", None, payload.model_dump())
    await db.commit()
    policy = await resolve_free_policy(db)
    row = await get_free_plan_row(db)
    out = free_plan_out(row, policy)
    warnings: list[str] = []
    if not row.is_active:
        warnings.append("FREE faolsiz: obunasi yo'q foydalanuvchilar hech qanday ko'nikma, AI yoki imtihonga ega emas.")
    if row.ai_limit == 0:
        warnings.append("Umumiy AI pool 0: obunasi yo'q foydalanuvchilar AI baholashdan foydalana olmaydi.")
    out["warnings"] = warnings
    return out


async def _count_users_on_free(db: AsyncSession) -> int:
    total, _rows = await users_on_free_query(db, limit=1, offset=0)
    return total


@free_router.get("/users")
async def list_users_on_free(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_role(*ADMIN_ROLES)),
):
    total, rows = await users_on_free_query(db, limit=limit, offset=offset)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [{"id": str(u.id), "is_active": u.is_active, "global_role": u.global_role.value} for u in rows],
    }


# ---------------------------------------------------------------- user entitlements

async def user_entitlements_snapshot(db: AsyncSession, user_id: uuid.UUID) -> dict:
    """Foydalanuvchining HOZIRGI huquqlari va kvotalari (faqat o'qish)."""
    from app.modules.billing.entitlements import (
        SKILLS, _count_month, _count_week, _month_start_utc, _week_start, get_active_subscriptions,
        get_ai_quota, get_limits_for_user, get_user_tier, plan_allows_skill,
    )
    from app.modules.exams.mock.models import MockRegistration

    paid = await get_active_subscriptions(db, user_id)
    tier = await get_user_tier(db, user_id)
    source = "paid" if paid else "free"
    skills = {s: await plan_allows_skill(db, user_id, s) for s in SKILLS}
    weekly, monthly = await get_limits_for_user(db, user_id, tier)
    practice = {
        "week_used": await _count_week(db, user_id, _week_start()),
        "week_limit": weekly,
        "month_used": await _count_month(db, user_id),
        "month_limit": monthly,
    }
    ai = await get_ai_quota(db, user_id)
    from app.modules.billing.limit_overrides import override_value
    exam_override = await override_value(db, user_id, "exam")
    if exam_override is not None:
        exam_limit = exam_override
        exam_source = "override"
    elif paid:
        # Pullik tarif: exam_limit maydonini o'qiymiz. 0/NULL = cheklanmagan.
        plan = await db.get(SubscriptionPlan, paid[0].plan_id)
        plan_limit = plan.exam_limit if plan else None
        exam_limit = None if (plan_limit is None or plan_limit == 0) else plan_limit
        exam_source = "paid"
    else:
        exam_limit = (await resolve_free_policy(db)).exam_limit
        exam_source = "free"
    used = int((await db.scalar(select(func.count(MockRegistration.id)).where(
        MockRegistration.user_id == user_id, MockRegistration.created_at >= _month_start_utc(),
    ))) or 0)
    exam = {"limit": exam_limit, "used_this_month": used, "override": exam_override, "source": exam_source}
    overrides_out = await list_overrides(db, user_id)
    return {
        "user_id": str(user_id),
        "source": source,
        "tier": tier.value,
        "active_paid_subscriptions": [
            {"id": s.id, "plan_id": s.plan_id, "start_date": s.start_date.isoformat(), "end_date": s.end_date.isoformat()}
            for s in paid
        ],
        "skills": skills,
        "practice": practice,
        "ai": ai,
        "exam": exam,
        "limit_overrides": overrides_out,
    }


@user_router.get("/{user_id}/entitlements")
async def get_user_entitlements(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_role(*ADMIN_ROLES)),
):
    if await db.get(User, user_id) is None:
        raise HTTPException(404, "Foydalanuvchi topilmadi")
    return await user_entitlements_snapshot(db, user_id)


# ---------------------------------------------------------------- assign plan (paid or FREE)

class AssignPlanIn(BaseModel):
    plan_id: Optional[int] = Field(..., description="Tarif id; null = FREE (faqat pullik obuna yo'q bo'lsa)")
    note: Optional[str] = Field(None, max_length=500)


@user_router.post("/{user_id}/plan")
async def assign_user_plan(
    user_id: uuid.UUID,
    payload: AssignPlanIn,
    admin: User = Depends(require_role(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    """Foydalanuvchi tarifini o'zgartirish.

    - plan_id = pullik tarif: odatdagi grant (navbat qoidalari bilan), tarix yoziladi.
    - plan_id = null (FREE): faol yoki navbatdagi pullik obuna bo'lsa RAD ETILADI (to'lov kunlari jim o'chmasin).
      Avval admin obunani aniq bekor qiladi (POST /admin/billing/users/{id}/subscription/cancel).
    """
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "Foydalanuvchi topilmadi")
    from app.modules.billing.entitlements import lock_user_row
    await lock_user_row(db, user_id)
    now = _now()

    if payload.plan_id is None:
        blocking = int((await db.scalar(select(func.count(UserSubscription.id)).where(
            UserSubscription.user_id == user_id,
            UserSubscription.is_active.is_(True),
            UserSubscription.end_date > now,
        ))) or 0)
        if blocking:
            raise HTTPException(
                409,
                f"Foydalanuvchida {blocking} ta faol yoki navbatdagi pullik obuna bor. "
                "Ularni aniq bekor qiling, so'ng FREE'ga o'tkazing (to'lovli kunlar jim o'chirilmaydi).",
            )
        db.add(UserPlanEvent(user_id=user_id, admin_id=admin.id, action="assign_free", plan_id=None,
                             plan_name=None, duration_days=None, note=payload.note))
        await write_audit(db, admin.id, "plan_assign_free", user_id, {"note": payload.note})
        await db.commit()
        return {"user_id": str(user_id), "source": "free", "subscription_id": None}

    plan = await db.get(SubscriptionPlan, payload.plan_id)
    if plan is None:
        raise HTTPException(404, "Tarif topilmadi")
    ensure_sellable(plan)
    if not plan.is_active:
        raise HTTPException(409, "Tarif faolsiz")
    sub = await grant_subscription(db, user_id, plan, now)
    db.add(UserPlanEvent(user_id=user_id, admin_id=admin.id, action="assign_plan", plan_id=plan.id,
                         plan_name=plan.name, duration_days=plan.duration_days, note=payload.note))
    await write_audit(db, admin.id, "plan_assign", user_id, {"plan_id": plan.id, "plan_name": plan.name,
                                                            "note": payload.note})
    await db.commit()
    return {
        "user_id": str(user_id),
        "source": "paid",
        "subscription_id": sub.id,
        "plan_id": plan.id,
        "start_date": sub.start_date.isoformat(),
        "end_date": sub.end_date.isoformat(),
    }


@user_router.get("/{user_id}/history")
async def get_user_plan_history(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_role(*ADMIN_ROLES)),
):
    if await db.get(User, user_id) is None:
        raise HTTPException(404, "Foydalanuvchi topilmadi")
    subs = (await db.execute(
        select(UserSubscription, SubscriptionPlan)
        .join(SubscriptionPlan, UserSubscription.plan_id == SubscriptionPlan.id, isouter=True)
        .where(UserSubscription.user_id == user_id).order_by(UserSubscription.start_date.desc(), UserSubscription.id.desc())
    )).all()
    events = (await db.execute(
        select(UserPlanEvent).where(UserPlanEvent.user_id == user_id).order_by(UserPlanEvent.id.desc())
    )).scalars().all()
    return {
        "subscriptions": [
            {
                "id": s.id, "plan_id": s.plan_id, "plan_name": p.name if p else None,
                "tier": p.tier.value if p else None, "start_date": s.start_date.isoformat(),
                "end_date": s.end_date.isoformat(), "is_active": s.is_active,
            }
            for s, p in subs
        ],
        "plan_events": [
            {
                "id": e.id, "action": e.action, "plan_id": e.plan_id, "plan_name": e.plan_name,
                "duration_days": e.duration_days, "admin_id": str(e.admin_id) if e.admin_id else None,
                "note": e.note, "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in events
        ],
    }


# ---------------------------------------------------------------- individual limit overrides

class LimitOverrideIn(BaseModel):
    kind: str = Field(..., description=f"Biri: {', '.join(KINDS)}")
    value: int = Field(..., ge=0, le=LIMIT_MAX)
    expires_at: Optional[datetime] = Field(None, description="Ixtiyoriy muddat (UTC). Bo'sh = muddatsiz.")
    reason: str = Field(..., min_length=3, max_length=500, description="Nima sababdan o'zgartirildi")


class LimitRevokeIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


@user_router.get("/{user_id}/limit-overrides")
async def get_limit_overrides(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_role(*ADMIN_ROLES)),
):
    if await db.get(User, user_id) is None:
        raise HTTPException(404, "Foydalanuvchi topilmadi")
    return {"items": await list_overrides(db, user_id)}


@user_router.post("/{user_id}/limit-overrides", status_code=201)
async def set_limit_override(
    user_id: uuid.UUID,
    payload: LimitOverrideIn,
    admin: User = Depends(require_role(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    """Individual limit berish. Oldingi faol limit (shu turdagi) avtomatik bekor qilinib tarixda qoladi."""
    if await db.get(User, user_id) is None:
        raise HTTPException(404, "Foydalanuvchi topilmadi")
    row = await create_override(
        db, actor=admin, user_id=user_id, kind=payload.kind, value=payload.value,
        expires_at=payload.expires_at, reason=payload.reason,
    )
    await db.commit()
    return {"id": row.id, "kind": row.kind, "value": row.value,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None, "status": "active"}


@user_router.delete("/{user_id}/limit-overrides/{override_id}")
async def remove_limit_override(
    user_id: uuid.UUID,
    override_id: int,
    payload: Optional[LimitRevokeIn] = None,
    admin: User = Depends(require_role(*ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    row = await revoke_override(db, actor=admin, user_id=user_id, override_id=override_id,
                                reason=payload.reason if payload else None)
    await db.commit()
    return {"id": row.id, "status": "revoked"}


# ---------------------------------------------------------------- audit log

@audit_router.get("")
async def list_audit_log(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    target_user_id: Optional[uuid.UUID] = Query(None),
    action: Optional[str] = Query(None, max_length=64),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_role(*ADMIN_ROLES)),
):
    from sqlalchemy import func as _func
    base = select(AdminAuditLog)
    if target_user_id is not None:
        base = base.where(AdminAuditLog.target_user_id == target_user_id)
    if action:
        base = base.where(AdminAuditLog.action == action)
    total = int((await db.scalar(select(_func.count()).select_from(base.subquery()))) or 0)
    rows = (await db.execute(base.order_by(AdminAuditLog.id.desc()).limit(limit).offset(offset))).scalars().all()
    return {
        "total": total, "limit": limit, "offset": offset,
        "items": [{
            "id": r.id, "action": r.action,
            "actor_id": str(r.actor_id) if r.actor_id else None,
            "target_user_id": str(r.target_user_id) if r.target_user_id else None,
            "payload": r.payload,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        } for r in rows],
    }
