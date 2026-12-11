"""FREE tarifini admin to'liq boshqarishi: konfiguratsiya, ruxsatlar, kvotalar, o'tishlar, avtorizatsiya.

Qamrab olinadi: migratsiya seed; yaratish/tahrirlash; validatsiya; har bir ko'nikma ruxsati; haftalik/oylik
amaliyot limiti; AI pool va Writing/Speaking cheklovlari; to'liq imtihon limiti; faollashtirish/o'chirish
(deny-by-default); avtomatik FREE; FREE<->PLUS o'tishlari; pullik obunani himoya; sotilmaslik; FREE yo'q holati;
admin avtorizatsiyasi.
"""
import os
import tempfile
import types
import uuid
from datetime import datetime, timedelta, timezone

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp}/test_free_plan.db"

import pydantic
import pytest
import pytest_asyncio
from fastapi import HTTPException
from fastapi.routing import APIRoute
from sqlalchemy import delete, select, text

from app.core import database as dbm
from app.core.database import init_db
from app.modules.auth.models import User, UserRole
from app.modules.billing import entitlements
from app.modules.billing.free_plan import (
    FreePlanIn, enforce_free_exam_limit, get_free_plan_row, resolve_free_policy, upsert_free_plan,
)
from app.modules.billing.free_plan_admin import (
    AssignPlanIn, assign_user_plan, free_router, get_user_entitlements, get_user_plan_history,
    list_users_on_free, put_free_plan, user_router,
)
from app.modules.billing.models import AIUsage, SubscriptionPlan, SubscriptionTier, UserSubscription
from app.modules.billing.review import grant_subscription
from app.modules.billing.router import PlanUpdate, admin_delete_plan, admin_update_plan, list_plans, _cancel_live_subscriptions
from app.modules.auth.dependencies import require_role

ADMIN = types.SimpleNamespace(id=None, global_role=UserRole.ADMIN)   # id fixture'da haqiqiy user bilan to'ldiriladi
ADMIN_ROLES = (UserRole.ADMIN, UserRole.SUPER_ADMIN)
DEFAULT_CFG = dict(
    name="FREE", description=None, is_active=True, included_skills=["READING", "LISTENING", "WRITING"],
    ai_limit=0, writing_ai_limit=None, speaking_ai_limit=None,
    practice_weekly_limit=None, practice_monthly_limit=None, exam_limit=None,
)


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _db():
    await init_db()
    async with dbm.AsyncSessionLocal() as s:
        admin_user = User(global_role=UserRole.ADMIN, is_active=True)
        s.add(admin_user)
        await s.commit()
        ADMIN.id = admin_user.id
    yield
    await dbm.engine.dispose()


async def _apply(**overrides) -> None:
    cfg = {**DEFAULT_CFG, **overrides}
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**cfg))
        await s.commit()


@pytest_asyncio.fixture
async def free_default():
    """Har test oxirida FREE'ni standart holatga qaytaradi."""
    await _apply()
    yield
    await _apply()


async def _user() -> uuid.UUID:
    async with dbm.AsyncSessionLocal() as s:
        u = User(global_role=UserRole.STUDENT, is_active=True)
        s.add(u)
        await s.commit()
        return u.id


async def _plan(tier: SubscriptionTier, skills=("READING", "LISTENING", "WRITING", "SPEAKING")) -> int:
    async with dbm.AsyncSessionLocal() as s:
        p = SubscriptionPlan(name=f"fp-{uuid.uuid4().hex[:10]}", price=1000, duration_days=30, tier=tier,
                             ai_limit=0, exam_limit=0, included_skills=list(skills), ai_enabled=False)
        s.add(p)
        await s.commit()
        return p.id


async def _allows(uid, skill: str) -> bool:
    async with dbm.AsyncSessionLocal() as s:
        return await entitlements.plan_allows_skill(s, uid, skill)


async def _practice(uid, test_id: str) -> None:
    async with dbm.AsyncSessionLocal() as s:
        await entitlements.enforce_practice_limit(s, uid, "READING", test_id)
        await s.commit()


async def _practice_status(uid, test_id: str) -> int:
    try:
        await _practice(uid, test_id)
        return 200
    except HTTPException as exc:
        return exc.status_code


# ---------------------------------------------------------------- 1. seed

async def test_migration_seeds_free_plan_from_legacy_defaults():
    """Migratsiya FREE qatorini yaratadi; qiymatlar joriy samarali holatni saqlaydi (status quo)."""
    async with dbm.AsyncSessionLocal() as s:
        row = await get_free_plan_row(s)
        assert row is not None
        assert row.tier == SubscriptionTier.FREE
        assert row.is_active is True
        assert sorted(row.included_skills) == ["LISTENING", "READING", "WRITING"]
        assert row.ai_limit == 0
        # Amaliyot limiti: migratsiya 0009 dagi legacy FREE qiymati (20/hafta) — status quo.
        legacy_weekly = await s.scalar(text("SELECT weekly_limit FROM tier_practice_limits WHERE tier = 'FREE'"))
        assert row.practice_weekly_limit == legacy_weekly == 20
        assert row.practice_monthly_limit is None
        assert row.exam_limit is None


# ---------------------------------------------------------------- 2. validation

@pytest.mark.parametrize("overrides", [
    {"practice_weekly_limit": 10, "practice_monthly_limit": 5},      # haftalik > oylik
    {"ai_limit": 5, "writing_ai_limit": 9},                          # writing cap > pool
    {"ai_limit": 5, "speaking_ai_limit": 6},                         # speaking cap > pool
    {"included_skills": ["READING", "FOO"]},                         # noma'lum ko'nikma
    {"ai_limit": -1},                                                # manfiy
    {"name": "   "},                                                 # bo'sh nom
])
def test_invalid_free_config_is_rejected(overrides):
    with pytest.raises(pydantic.ValidationError):
        FreePlanIn(**{**DEFAULT_CFG, **overrides})


def test_missing_limit_key_is_rejected_not_silently_unlimited():
    """Null aniq yuborilishi shart: maydon yo'q bo'lsa — xato (jim 'cheklanmagan' emas)."""
    cfg = dict(DEFAULT_CFG)
    cfg.pop("practice_weekly_limit")
    with pytest.raises(pydantic.ValidationError):
        FreePlanIn(**cfg)


# ---------------------------------------------------------------- 3. create/edit

async def test_free_plan_edit_keeps_single_row_and_changes_name_description(free_default):
    async with dbm.AsyncSessionLocal() as s:
        first = (await get_free_plan_row(s)).id
    await _apply(name="Bepul A", description="Yangi tavsif")
    await _apply(name="Bepul B")
    async with dbm.AsyncSessionLocal() as s:
        row = await get_free_plan_row(s)
        assert row.id == first
        assert row.name == "Bepul B"
        count = len((await s.execute(select(SubscriptionPlan).where(SubscriptionPlan.tier == SubscriptionTier.FREE))).scalars().all())
        assert count == 1


# ---------------------------------------------------------------- 4. feature permissions

async def test_each_skill_permission_follows_free_config(free_default):
    uid = await _user()
    await _apply(included_skills=["READING"])
    assert await _allows(uid, "READING") is True
    assert await _allows(uid, "LISTENING") is False
    assert await _allows(uid, "WRITING") is False
    assert await _allows(uid, "SPEAKING") is False
    await _apply(included_skills=["SPEAKING"])
    assert await _allows(uid, "SPEAKING") is True
    assert await _allows(uid, "READING") is False


# ---------------------------------------------------------------- 5. practice quotas

async def test_weekly_practice_limit_is_enforced(free_default):
    uid = await _user()
    await _apply(practice_weekly_limit=2, practice_monthly_limit=None)
    assert await _practice_status(uid, "w-1") == 200
    assert await _practice_status(uid, "w-2") == 200
    assert await _practice_status(uid, "w-3") == 429


async def test_monthly_practice_limit_is_enforced(free_default):
    uid = await _user()
    await _apply(practice_weekly_limit=None, practice_monthly_limit=2)
    assert await _practice_status(uid, "m-1") == 200
    assert await _practice_status(uid, "m-2") == 200
    assert await _practice_status(uid, "m-3") == 429


async def test_null_practice_limit_means_explicit_unlimited(free_default):
    uid = await _user()
    await _apply(practice_weekly_limit=None, practice_monthly_limit=None)
    for i in range(5):
        assert await _practice_status(uid, f"u-{i}") == 200


# ---------------------------------------------------------------- 6. AI quotas

async def _ai_rows(uid, feature: str, n: int) -> None:
    async with dbm.AsyncSessionLocal() as s:
        for _ in range(n):
            s.add(AIUsage(user_id=uid, feature=feature, billing_source="subscription",
                          job_id=uuid.uuid4().int % 2_000_000_000, purchased_units=0))
        await s.commit()


async def test_ai_pool_and_writing_cap(free_default):
    uid = await _user()
    await _apply(ai_limit=5, writing_ai_limit=2, speaking_ai_limit=None)
    async with dbm.AsyncSessionLocal() as s:
        q_writing = await entitlements.get_ai_quota(s, uid, feature="writing")
        q_speaking = await entitlements.get_ai_quota(s, uid, feature="speaking")
    assert q_writing["subscription_remaining"] == 2
    assert q_speaking["subscription_remaining"] == 5
    await _ai_rows(uid, "writing", 2)
    async with dbm.AsyncSessionLocal() as s:
        q_writing = await entitlements.get_ai_quota(s, uid, feature="writing")
        q_speaking = await entitlements.get_ai_quota(s, uid, feature="speaking")
    assert q_writing["subscription_remaining"] == 0          # writing cap tugadi
    assert q_speaking["subscription_remaining"] == 3         # umumiy pool'dan qolgan
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await entitlements.enforce_ai_quota(s, uid, 1, feature="writing")
        assert exc.value.status_code == 429


async def test_zero_ai_pool_denies_ai_for_free_users(free_default):
    uid = await _user()
    await _apply(ai_limit=0)
    async with dbm.AsyncSessionLocal() as s:
        q = await entitlements.get_ai_quota(s, uid, feature="speaking")
    assert q["monthly_limit"] == 0 and q["subscription_remaining"] == 0


# ---------------------------------------------------------------- 7. exam limit

async def test_exam_limit_zero_blocks_and_null_allows(free_default):
    uid = await _user()
    await _apply(exam_limit=0)
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await enforce_free_exam_limit(s, uid)
        assert exc.value.status_code == 429
    await _apply(exam_limit=None)
    async with dbm.AsyncSessionLocal() as s:
        assert await enforce_free_exam_limit(s, uid) is None


# ---------------------------------------------------------------- 8. activation / deny-by-default

async def test_deactivating_free_denies_everything_and_reactivating_restores(free_default):
    uid = await _user()
    await _apply(practice_weekly_limit=None, practice_monthly_limit=None, ai_limit=3)
    assert await _allows(uid, "READING") is True
    await _apply(is_active=False)
    async with dbm.AsyncSessionLocal() as s:
        policy = await resolve_free_policy(s)
        assert policy.deny_all is True
        assert policy.skills == frozenset()
        assert await entitlements.get_limits(s, SubscriptionTier.FREE) == (0, 0)
        assert (await entitlements.get_ai_quota(s, uid))["monthly_limit"] == 0
        with pytest.raises(HTTPException) as exc:
            await enforce_free_exam_limit(s, uid)
        assert exc.value.status_code == 403
    assert await _allows(uid, "READING") is False
    assert await _practice_status(uid, "deny-1") == 429
    await _apply(is_active=True, practice_weekly_limit=None, practice_monthly_limit=None, ai_limit=3)
    assert await _allows(uid, "READING") is True
    assert await _practice_status(uid, "restore-1") == 200


async def test_missing_free_plan_denies_by_default(free_default):
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await s.execute(delete(SubscriptionPlan).where(SubscriptionPlan.tier == SubscriptionTier.FREE))
        await s.commit()
    try:
        async with dbm.AsyncSessionLocal() as s:
            policy = await resolve_free_policy(s)
            assert policy.missing is True and policy.deny_all is True
        assert await _allows(uid, "READING") is False
        assert await _practice_status(uid, "missing-1") == 429
    finally:
        await _apply()


# ---------------------------------------------------------------- 9. automatic FREE, transitions

async def test_user_without_subscription_uses_free_configuration(free_default):
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        assert await entitlements.get_user_tier(s, uid) == SubscriptionTier.FREE
    await _apply(included_skills=["LISTENING"])
    assert await _allows(uid, "LISTENING") is True
    assert await _allows(uid, "READING") is False


async def test_free_to_plus_and_back_with_history(free_default):
    uid = await _user()
    plus = await _plan(SubscriptionTier.PLUS)
    async with dbm.AsyncSessionLocal() as s:
        await assign_user_plan(uid, AssignPlanIn(plan_id=plus, note="upgrade"), admin=ADMIN, db=s)
    async with dbm.AsyncSessionLocal() as s:
        assert await entitlements.get_user_tier(s, uid) == SubscriptionTier.PLUS
    # aktiv pullik obuna bo'lsa FREE'ga qaytarish rad etiladi (to'lovli kunlar jim o'chmasin)
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await assign_user_plan(uid, AssignPlanIn(plan_id=None), admin=ADMIN, db=s)
        assert exc.value.status_code == 409
    async with dbm.AsyncSessionLocal() as s:
        await _cancel_live_subscriptions(s, uid)
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        await assign_user_plan(uid, AssignPlanIn(plan_id=None, note="back to free"), admin=ADMIN, db=s)
    async with dbm.AsyncSessionLocal() as s:
        assert await entitlements.get_user_tier(s, uid) == SubscriptionTier.FREE
        hist = await get_user_plan_history(uid, db=s, _=ADMIN)
    actions = [e["action"] for e in hist["plan_events"]]
    assert actions == ["assign_free", "assign_plan"]


# ---------------------------------------------------------------- 10. paid protection

async def test_free_changes_never_alter_paid_subscription(free_default):
    uid = await _user()
    plus = await _plan(SubscriptionTier.PLUS, skills=("READING", "SPEAKING"))
    async with dbm.AsyncSessionLocal() as s:
        plan = await s.get(SubscriptionPlan, plus)
        sub = await grant_subscription(s, uid, plan, datetime.now(timezone.utc))
        await s.commit()
        sub_id = sub.id
    async with dbm.AsyncSessionLocal() as s:
        before = await s.get(UserSubscription, sub_id)
        snap = (before.plan_id, before.start_date, before.end_date, before.is_active)
    await _apply(included_skills=[], ai_limit=0, practice_weekly_limit=0, practice_monthly_limit=0, is_active=False)
    async with dbm.AsyncSessionLocal() as s:
        after = await s.get(UserSubscription, sub_id)
        assert (after.plan_id, after.start_date, after.end_date, after.is_active) == snap
        assert await entitlements.get_user_tier(s, uid) == SubscriptionTier.PLUS
    assert await _allows(uid, "READING") is True      # pullik tarif ko'nikmasi o'zgarmaydi
    assert await _practice_status(uid, "paid-still-works") == 200


# ---------------------------------------------------------------- 11. sellability

async def test_free_plan_cannot_be_sold_or_edited_as_generic_plan(free_default):
    async with dbm.AsyncSessionLocal() as s:
        free_id = (await get_free_plan_row(s)).id
        plan = await s.get(SubscriptionPlan, free_id)
        with pytest.raises(HTTPException) as exc:
            await grant_subscription(s, await _user(), plan, datetime.now(timezone.utc))
        assert exc.value.status_code == 422
    async with dbm.AsyncSessionLocal() as s:
        rows = await list_plans(db=s)
        assert all(getattr(p, "tier", None) != SubscriptionTier.FREE for p in rows)
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await admin_update_plan(free_id, PlanUpdate(name="Boshqa"), _=ADMIN, db=s)
        assert exc.value.status_code == 422
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await admin_delete_plan(free_id, _=ADMIN, db=s)
        assert exc.value.status_code == 422
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await assign_user_plan(await _user(), AssignPlanIn(plan_id=free_id), admin=ADMIN, db=s)
        assert exc.value.status_code == 422


# ---------------------------------------------------------------- 12. admin views

async def test_users_on_free_listing_excludes_paid_users(free_default):
    free_user = await _user()
    paid_user = await _user()
    plus = await _plan(SubscriptionTier.PLUS)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, paid_user, await s.get(SubscriptionPlan, plus), datetime.now(timezone.utc))
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        out = await list_users_on_free(limit=200, offset=0, db=s, _=ADMIN)
    ids = {item["id"] for item in out["items"]}
    assert str(free_user) in ids
    assert str(paid_user) not in ids


async def test_entitlements_snapshot_reports_current_free_rights(free_default):
    uid = await _user()
    await _apply(included_skills=["READING"], practice_weekly_limit=4, practice_monthly_limit=10, ai_limit=7, exam_limit=2)
    async with dbm.AsyncSessionLocal() as s:
        snap = await get_user_entitlements(uid, db=s, _=ADMIN)
    assert snap["source"] == "free"
    assert snap["skills"]["READING"] is True and snap["skills"]["WRITING"] is False
    assert snap["practice"]["week_limit"] == 4 and snap["practice"]["month_limit"] == 10
    assert snap["ai"]["monthly_limit"] == 7
    assert snap["exam"]["limit"] == 2


# ---------------------------------------------------------------- 13. authorization

def test_every_new_admin_endpoint_requires_admin_role():
    for router in (free_router, user_router):
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            checkers = [d for d in route.dependant.dependencies
                        if getattr(d.call, "__qualname__", "").endswith("_checker")]
            assert checkers, f"{route.path} admin rolini tekshirmaydi"


async def test_role_checker_rejects_student_and_accepts_admin():
    checker = require_role(*ADMIN_ROLES)
    student = types.SimpleNamespace(id=uuid.uuid4(), global_role=UserRole.STUDENT)
    with pytest.raises(HTTPException) as exc:
        await checker(current_user=student)
    assert exc.value.status_code == 403
    admin = types.SimpleNamespace(id=uuid.uuid4(), global_role=UserRole.ADMIN, is_active=True)
    assert await checker(current_user=admin) is admin
