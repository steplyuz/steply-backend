"""Pricing/subscription va referal audit uchun regressiya testlari.

Qamrab olinadi:
- practice kvotasi: bir test qayta-qayta ishlanganda har yangi urinish bitta birlik sarflaydi;
- foydalanuvchi obunani bekor qilganda barcha faol obunalar to'xtaydi;
- referal mukofoti bir kvalifikatsiyali hodisa uchun bir marta beriladi;
- referal limiti (max_rewards_per_user) takroriy qualify'da oshmaydi;
- self-referral va noto'g'ri kod mukofot bermaydi.
"""
import asyncio
import os
import tempfile
import types
import uuid
from datetime import datetime, timedelta, timezone

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp}/test_billing_referral_audit.db"

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select

from app.core import database as dbm
from app.core.database import init_db
from app.modules.auth.models import User, UserRole
from app.modules.billing import entitlements
from app.modules.billing.models import (
    GlobalPracticeUsageLog, SubscriptionPlan, SubscriptionTier, TierPracticeLimit, UserSubscription,
)
from app.modules.billing.router import cancel_my_subscription
from app.modules.referral import service as referral
from app.modules.exams.mock.models import PracticeAttempt
from app.modules.referral.models import Referral, ReferralCode, ReferralCredit, ReferralSettings
from app.modules.exams.mock.models import SkillType


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _db():
    await init_db()
    yield
    await dbm.engine.dispose()


_CREATED_ATTEMPTS: list[int] = []


@pytest_asyncio.fixture(autouse=True)
async def _cleanup_practice_attempts():
    """Bu modul yaratgan practice urinishlarini o'chiradi, toki boshqa testlarning global sanoqlari buzilmasin."""
    yield
    if _CREATED_ATTEMPTS:
        async with dbm.AsyncSessionLocal() as s:
            await s.execute(delete(GlobalPracticeUsageLog).where(GlobalPracticeUsageLog.attempt_id.in_(_CREATED_ATTEMPTS)))
            await s.execute(delete(PracticeAttempt).where(PracticeAttempt.id.in_(_CREATED_ATTEMPTS)))
            await s.commit()
        _CREATED_ATTEMPTS.clear()


async def _user() -> uuid.UUID:
    async with dbm.AsyncSessionLocal() as s:
        user = User(global_role=UserRole.STUDENT, is_active=True)
        s.add(user)
        await s.commit()
        return user.id


async def _plan(tier: SubscriptionTier, days: int = 30) -> int:
    async with dbm.AsyncSessionLocal() as s:
        plan = SubscriptionPlan(
            name=f"audit-{uuid.uuid4().hex[:10]}", price=100000, duration_days=days, tier=tier,
            ai_limit=0, exam_limit=0, included_skills=["READING"], ai_enabled=False,
        )
        s.add(plan)
        await s.commit()
        return plan.id


async def _active_sub(user_id, plan_id: int, days: int = 30) -> None:
    now = datetime.now(timezone.utc)
    async with dbm.AsyncSessionLocal() as s:
        s.add(UserSubscription(
            user_id=user_id, plan_id=plan_id, start_date=now - timedelta(days=1),
            end_date=now + timedelta(days=days), is_active=True,
        ))
        await s.commit()


async def _attempt(user_id, test_id: str) -> int:
    """Haqiqiy practice urinish qatori (attempt_id FK uchun)."""
    async with dbm.AsyncSessionLocal() as s:
        att = PracticeAttempt(user_id=user_id, skill=SkillType.READING, test_id=test_id, mode="FULL_PRACTICE")
        s.add(att)
        await s.commit()
        _CREATED_ATTEMPTS.append(att.id)
        return att.id


async def _set_weekly_limit(tier: SubscriptionTier, limit: int | None) -> None:
    async with dbm.AsyncSessionLocal() as s:
        row = (await s.execute(select(TierPracticeLimit).where(TierPracticeLimit.tier == tier))).scalar_one_or_none()
        if row is None:
            s.add(TierPracticeLimit(tier=tier, weekly_limit=limit, monthly_limit=None))
        else:
            row.weekly_limit = limit
        await s.commit()


# ---------------------------------------------------------------------------
# 1. Practice kvotasi: bir testni qayta ishlash
# ---------------------------------------------------------------------------

async def test_new_practice_attempt_of_same_test_consumes_quota():
    """Kod hujjatida: yangi attempt_id bilan ayni test qayta ishlansa, yana bitta birlik sarflanadi.

    Oldingi kod (user+test+week bo'yicha OR) ikkinchi urinishni bepul o'tkazardi.
    """
    await _set_weekly_limit(SubscriptionTier.PLUS, 1)
    user_id = await _user()
    plan_id = await _plan(SubscriptionTier.PLUS)
    await _active_sub(user_id, plan_id)
    a1 = await _attempt(user_id, "test-A")
    a2 = await _attempt(user_id, "test-A")
    try:
        async with dbm.AsyncSessionLocal() as s:
            await entitlements.enforce_practice_limit(s, user_id, "READING", "test-A", attempt_id=a1)
            await s.commit()
        async with dbm.AsyncSessionLocal() as s:
            with pytest.raises(HTTPException) as exc:
                await entitlements.enforce_practice_limit(s, user_id, "READING", "test-A", attempt_id=a2)
            assert exc.value.status_code == 429
            await s.rollback()
    finally:
        await _set_weekly_limit(SubscriptionTier.PLUS, None)


async def test_retry_with_same_attempt_id_is_idempotent():
    """Bir xil attempt_id bilan takroriy chaqiruv ikkinchi marta sarflamaydi."""
    await _set_weekly_limit(SubscriptionTier.PLUS, 2)
    user_id = await _user()
    plan_id = await _plan(SubscriptionTier.PLUS)
    await _active_sub(user_id, plan_id)
    a = await _attempt(user_id, "test-B")
    try:
        for _ in range(3):
            async with dbm.AsyncSessionLocal() as s:
                await entitlements.enforce_practice_limit(s, user_id, "READING", "test-B", attempt_id=a)
                await s.commit()
        async with dbm.AsyncSessionLocal() as s:
            used = (await s.execute(select(GlobalPracticeUsageLog).where(
                GlobalPracticeUsageLog.user_id == user_id))).scalars().all()
            assert len(used) == 1
    finally:
        await _set_weekly_limit(SubscriptionTier.PLUS, None)


# ---------------------------------------------------------------------------
# 2. Obuna bekor qilish: barcha faol obunalar to'xtaydi
# ---------------------------------------------------------------------------

async def test_user_cancel_deactivates_all_active_subscriptions():
    """Bir vaqtda ikkita faol obuna bo'lsa, bekor qilish ikkalasini to'xtatishi kerak.

    Oldingi kod faqat bitta (eng uzoq muddatli) obunani o'chirardi, foydalanuvchi
    ikkinchi obuna orqali kirishni saqlab qolardi.
    """
    user_id = await _user()
    pro_id = await _plan(SubscriptionTier.PRO)
    plus_id = await _plan(SubscriptionTier.PLUS)
    await _active_sub(user_id, pro_id, days=30)
    await _active_sub(user_id, plus_id, days=10)

    async with dbm.AsyncSessionLocal() as s:
        await cancel_my_subscription(user=types.SimpleNamespace(id=user_id), db=s)

    async with dbm.AsyncSessionLocal() as s:
        remaining = await entitlements.get_active_subscriptions(s, user_id)
        assert remaining == []
        assert await entitlements.get_user_tier(s, user_id) == SubscriptionTier.FREE


# ---------------------------------------------------------------------------
# 3. Referal: bir marta mukofot, limit, self-referral
# ---------------------------------------------------------------------------

async def _enable_referral(**overrides) -> None:
    async with dbm.AsyncSessionLocal() as s:
        row = await referral.get_settings(s)
        row.enabled = True
        row.reward_credits = overrides.get("reward_credits", 3)
        row.max_rewards_per_user = overrides.get("max_rewards_per_user")
        row.reward_tier_days = 0
        row.reward_plan_id = None
        row.credit_expiry_days = None
        await s.commit()


async def _referred_pair(code_owner: uuid.UUID) -> uuid.UUID:
    """Yangi user referal kod bilan ro'yxatdan o'tadi va onboarding tugallanmagan (PENDING) holatda qoladi."""
    new_user = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await referral.attach_referral(s, new_user, await _code_of(code_owner))
        await s.commit()
    return new_user


async def _code_of(user_id: uuid.UUID) -> str:
    async with dbm.AsyncSessionLocal() as s:
        code = await referral.ensure_code(s, user_id)
        await s.commit()
        return code


async def test_self_referral_and_bad_code_are_ignored():
    await _enable_referral()
    owner = await _user()
    own_code = await _code_of(owner)
    async with dbm.AsyncSessionLocal() as s:
        assert await referral.attach_referral(s, owner, own_code) is None
        assert await referral.attach_referral(s, await _user(), "NOSUCHCODE") is None
        await s.commit()


async def test_qualify_grants_reward_only_once_per_referral():
    await _enable_referral(reward_credits=3)
    owner = await _user()
    referred = await _referred_pair(owner)

    async with dbm.AsyncSessionLocal() as s:
        first = await referral.qualify_referral(s, referred)
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        second = await referral.qualify_referral(s, referred)
        await s.commit()

    assert first is not None and first.status == referral.STATUS_QUALIFIED
    assert second is None
    async with dbm.AsyncSessionLocal() as s:
        credits = (await s.execute(select(ReferralCredit).where(ReferralCredit.user_id == owner))).scalars().all()
        assert len(credits) == 1 and credits[0].amount_total == 3


async def test_max_rewards_per_user_caps_qualification():
    await _enable_referral(reward_credits=1, max_rewards_per_user=1)
    owner = await _user()
    a = await _referred_pair(owner)
    b = await _referred_pair(owner)

    async with dbm.AsyncSessionLocal() as s:
        ra = await referral.qualify_referral(s, a)
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        rb = await referral.qualify_referral(s, b)
        await s.commit()

    assert ra.status == referral.STATUS_QUALIFIED
    assert rb.status == referral.STATUS_CAPPED
    async with dbm.AsyncSessionLocal() as s:
        total = (await s.execute(select(ReferralCredit).where(ReferralCredit.user_id == owner))).scalars().all()
        assert sum(c.amount_total for c in total) == 1


async def test_void_zeroes_credits_from_that_referral():
    await _enable_referral(reward_credits=5)
    owner = await _user()
    referred = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        await referral.qualify_referral(s, referred)
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        ref = (await s.execute(select(Referral).where(Referral.referred_id == referred))).scalar_one()
        await referral.void_referral(s, ref, "fraud check")
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        assert await referral.user_summary(s, owner) is not None
        summary = await referral.user_summary(s, owner)
        assert summary["credits_available"] == 0
        assert summary["qualified"] == 0


# ---------------------------------------------------------------------------
# 4. Admin tarif o'chirish: faqat ishlatilmagan tarif
# ---------------------------------------------------------------------------

async def test_admin_delete_plan_only_when_unused():
    from app.modules.billing.router import admin_delete_plan

    admin = types.SimpleNamespace(id=uuid.uuid4(), global_role=UserRole.ADMIN)

    unused = await _plan(SubscriptionTier.PLUS)
    async with dbm.AsyncSessionLocal() as s:
        out = await admin_delete_plan(plan_id=unused, _=admin, db=s)
        assert out == {"deleted": True, "id": unused}
    async with dbm.AsyncSessionLocal() as s:
        assert await s.get(SubscriptionPlan, unused) is None

    used = await _plan(SubscriptionTier.PLUS)
    user_id = await _user()
    await _active_sub(user_id, used)
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await admin_delete_plan(plan_id=used, _=admin, db=s)
        assert exc.value.status_code == 409
    async with dbm.AsyncSessionLocal() as s:
        assert await s.get(SubscriptionPlan, used) is not None


# ---------------------------------------------------------------------------
# 5. Obuna bekor qilish: faqat hozir amaldagi obuna (user va admin endpoint)
# ---------------------------------------------------------------------------

async def _sub_window(user_id, plan_id: int, start_days: int, end_days: int, is_active: bool = True) -> int:
    """start_days/end_days — hozirgi vaqtdan boshlab kunlarda (manfiy = o'tmishda)."""
    now = datetime.now(timezone.utc)
    async with dbm.AsyncSessionLocal() as s:
        sub = UserSubscription(
            user_id=user_id, plan_id=plan_id,
            start_date=now + timedelta(days=start_days), end_date=now + timedelta(days=end_days),
            is_active=is_active,
        )
        s.add(sub)
        await s.commit()
        return sub.id


async def _sub_flags(sub_id: int) -> bool:
    async with dbm.AsyncSessionLocal() as s:
        return (await s.get(UserSubscription, sub_id)).is_active


async def _user_cancel(user_id) -> None:
    async with dbm.AsyncSessionLocal() as s:
        await cancel_my_subscription(user=types.SimpleNamespace(id=user_id), db=s)


async def _admin_cancel(user_id) -> None:
    from app.modules.billing.router import admin_cancel_user_subscription
    admin = types.SimpleNamespace(id=uuid.uuid4(), global_role=UserRole.ADMIN)
    async with dbm.AsyncSessionLocal() as s:
        await admin_cancel_user_subscription(user_id=user_id, _=admin, db=s)


async def test_user_cancel_keeps_queued_subscription_for_later():
    """Hozirgi obuna bekor qilinadi; navbatdagi (hali boshlanmagan) obuna saqlanadi va keyin boshlanadi."""
    user_id = await _user()
    plus = await _plan(SubscriptionTier.PLUS)
    pro = await _plan(SubscriptionTier.PRO)
    active = await _sub_window(user_id, plus, start_days=-1, end_days=10)
    queued = await _sub_window(user_id, pro, start_days=10, end_days=40)

    await _user_cancel(user_id)

    assert await _sub_flags(active) is False
    assert await _sub_flags(queued) is True
    async with dbm.AsyncSessionLocal() as s:
        assert await entitlements.get_user_tier(s, user_id) == SubscriptionTier.FREE


async def test_admin_cancel_keeps_queued_subscription_for_later():
    user_id = await _user()
    plus = await _plan(SubscriptionTier.PLUS)
    pro = await _plan(SubscriptionTier.PRO)
    active = await _sub_window(user_id, plus, start_days=-1, end_days=10)
    queued = await _sub_window(user_id, pro, start_days=10, end_days=40)

    await _admin_cancel(user_id)

    assert await _sub_flags(active) is False
    assert await _sub_flags(queued) is True


async def test_user_cancel_with_only_queued_subscription_returns_404():
    """Faqat navbatdagi obuna bo'lsa, bekor qilinadigan amaldagi obuna yo'q — 404 va hech narsa o'zgarmaydi."""
    user_id = await _user()
    pro = await _plan(SubscriptionTier.PRO)
    queued = await _sub_window(user_id, pro, start_days=5, end_days=35)
    with pytest.raises(HTTPException) as exc:
        await _user_cancel(user_id)
    assert exc.value.status_code == 404
    assert await _sub_flags(queued) is True


async def test_admin_cancel_with_only_queued_subscription_returns_404():
    user_id = await _user()
    pro = await _plan(SubscriptionTier.PRO)
    queued = await _sub_window(user_id, pro, start_days=5, end_days=35)
    with pytest.raises(HTTPException) as exc:
        await _admin_cancel(user_id)
    assert exc.value.status_code == 404
    assert await _sub_flags(queued) is True


async def test_cancel_cancels_all_concurrently_active_but_not_queued_or_expired():
    """PRO va PLUS bir vaqtda amaldagi bo'lsa ikkalasi ham o'chadi; navbatdagi va muddati tugagani o'zgarmaydi."""
    user_id = await _user()
    pro = await _plan(SubscriptionTier.PRO)
    plus = await _plan(SubscriptionTier.PLUS)
    a1 = await _sub_window(user_id, pro, start_days=-1, end_days=30)
    a2 = await _sub_window(user_id, plus, start_days=-2, end_days=10)
    queued = await _sub_window(user_id, plus, start_days=30, end_days=60)
    expired = await _sub_window(user_id, pro, start_days=-60, end_days=-30)

    await _admin_cancel(user_id)

    assert await _sub_flags(a1) is False
    assert await _sub_flags(a2) is False
    assert await _sub_flags(queued) is True
    assert await _sub_flags(expired) is True


async def test_user_cancel_multiple_active_keeps_queued():
    user_id = await _user()
    plus = await _plan(SubscriptionTier.PLUS)
    pro = await _plan(SubscriptionTier.PRO)
    await _sub_window(user_id, plus, start_days=-1, end_days=5)
    await _sub_window(user_id, pro, start_days=-1, end_days=20)
    queued = await _sub_window(user_id, plus, start_days=5, end_days=35)

    await _user_cancel(user_id)

    async with dbm.AsyncSessionLocal() as s:
        row = await s.get(UserSubscription, queued)
        assert row.is_active is True
        # SQLite naive datetime qaytaradi: solishtirishdan oldin UTC ga keltiramiz
        start = row.start_date if row.start_date.tzinfo else row.start_date.replace(tzinfo=timezone.utc)
        assert start > datetime.now(timezone.utc)
        assert await entitlements.get_active_subscriptions(s, user_id) == []


# ---------------------------------------------------------------------------
# 6. Referal bekor qilish (void): qaytarish, qayta qaytarish, tarix
# ---------------------------------------------------------------------------

from app.modules.billing.models import BalanceTransaction  # noqa: E402


async def _enable_referral_with_plan(plan_id: int, days: int, credits: int) -> None:
    async with dbm.AsyncSessionLocal() as s:
        row = await referral.get_settings(s)
        row.enabled = True
        row.reward_credits = credits
        row.max_rewards_per_user = None
        row.reward_plan_id = plan_id
        row.reward_tier_days = days
        row.credit_expiry_days = None
        await s.commit()


async def _qualified_referral(credits: int = 3, plan_id: int | None = None, days: int = 0):
    """Taklif qilgan (owner) va qualify bo'lgan referral. (owner_id, referred_id, referral_id) qaytaradi."""
    await _enable_referral(reward_credits=credits) if plan_id is None else await _enable_referral_with_plan(plan_id, days, credits)
    owner = await _user()
    referred = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        ref = await referral.qualify_referral(s, referred)
        await s.commit()
        return owner, referred, ref.id


async def _void(referral_id: int, reason: str = "fraud review") -> None:
    async with dbm.AsyncSessionLocal() as s:
        ref = await s.get(Referral, referral_id)
        await referral.void_referral(s, ref, reason)
        await s.commit()


async def _ledger(user_id) -> list[BalanceTransaction]:
    async with dbm.AsyncSessionLocal() as s:
        rows = (await s.execute(select(BalanceTransaction).where(BalanceTransaction.user_id == user_id)
                                .order_by(BalanceTransaction.id))).scalars().all()
        return list(rows)


async def _credits(user_id) -> list[ReferralCredit]:
    async with dbm.AsyncSessionLocal() as s:
        return list((await s.execute(select(ReferralCredit).where(ReferralCredit.user_id == user_id))).scalars().all())


async def test_void_unused_reward_forfeits_all_and_records_it():
    owner, _, ref_id = await _qualified_referral(credits=3)
    await _void(ref_id)

    credits = await _credits(owner)
    assert sum(c.amount_remaining for c in credits) == 0
    assert sum(c.amount_total for c in credits) == 3  # berilgan miqdor tarixda qoladi
    ledger = await _ledger(owner)
    reward = [t for t in ledger if t.reason == "referral_reward"]
    forfeit = [t for t in ledger if t.reason.startswith("referral_void")]
    assert [t.amount for t in reward] == [3]
    assert [t.amount for t in forfeit] == [-3]
    assert forfeit[0].reference_id == f"referral-{ref_id}"


async def test_void_after_partial_use_forfeits_only_unused_and_never_negative():
    owner, _, ref_id = await _qualified_referral(credits=3)
    async with dbm.AsyncSessionLocal() as s:
        assert await referral.consume_bonus_credit(s, owner) is True
        await s.commit()

    await _void(ref_id)

    credits = await _credits(owner)
    assert all(c.amount_remaining >= 0 for c in credits)
    assert sum(c.amount_remaining for c in credits) == 0
    ledger = await _ledger(owner)
    used = [t.amount for t in ledger if t.reason == "referral_credit_used"]
    forfeit = [t.amount for t in ledger if t.reason.startswith("referral_void")]
    assert used == [-1]
    assert forfeit == [-2]
    # Tarix balansi: berilgan = ishlatilgan + yo'qotilgan
    assert 3 + sum(used) + sum(forfeit) == 0


async def test_void_twice_is_rejected_and_records_single_forfeit():
    owner, _, ref_id = await _qualified_referral(credits=2)
    await _void(ref_id)
    with pytest.raises(ValueError):
        await _void(ref_id)

    forfeit = [t for t in await _ledger(owner) if t.reason.startswith("referral_void")]
    assert len(forfeit) == 1
    assert forfeit[0].amount == -2


async def test_void_after_subscription_reward_revokes_granted_days():
    """Biznes qoidasi: void'da referal bergan obuna kunlari qaytariladi (yangi qoida)."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, _, ref_id = await _qualified_referral(credits=1, plan_id=plus, days=30)

    async with dbm.AsyncSessionLocal() as s:
        assert len(await entitlements.get_active_subscriptions(s, owner)) == 1

    await _void(ref_id)

    async with dbm.AsyncSessionLocal() as s:
        ref = await s.get(Referral, ref_id)
        assert ref.status == referral.STATUS_VOIDED
        assert await entitlements.get_active_subscriptions(s, owner) == []
    assert sum(c.amount_remaining for c in await _credits(owner)) == 0


async def test_void_after_point_reward_forfeits_bonus_points_only():
    owner, _, ref_id = await _qualified_referral(credits=4)
    await _void(ref_id)
    async with dbm.AsyncSessionLocal() as s:
        summary = await referral.user_summary(s, owner)
    assert summary["credits_available"] == 0
    assert summary["qualified"] == 0


async def test_admin_stats_remaining_excludes_expired_credits():
    """Admin statistikasi muddati tugagan kreditlarni 'qolgan' deb sanamasligi kerak (user summary bilan bir xil)."""
    from app.modules.referral.admin_router import referral_stats
    owner = await _user()
    async with dbm.AsyncSessionLocal() as s:
        s.add(ReferralCredit(user_id=owner, referral_id=None, amount_total=5, amount_remaining=5,
                             expires_at=datetime.now(timezone.utc) - timedelta(days=1), reason="expired"))
        s.add(ReferralCredit(user_id=owner, referral_id=None, amount_total=2, amount_remaining=2,
                             expires_at=None, reason="active"))
        await s.commit()
    admin = types.SimpleNamespace(id=uuid.uuid4(), global_role=UserRole.ADMIN)
    async with dbm.AsyncSessionLocal() as s:
        stats = await referral_stats(db=s, _=admin)
    async with dbm.AsyncSessionLocal() as s:
        summary = await referral.user_summary(s, owner)
    assert summary["credits_available"] == 2
    # Statistikada faqat amalda mavjud kreditlar hisoblanadi: shu user uchun 2 (boshqa userlar ham bo'lishi mumkin)
    assert stats["credits_remaining"] >= 2
    async with dbm.AsyncSessionLocal() as s:
        global_available = await s.scalar(select(func.coalesce(func.sum(ReferralCredit.amount_remaining), 0))
                                          .where(ReferralCredit.user_id == owner,
                                                 ReferralCredit.amount_remaining > 0,
                                                 or_(ReferralCredit.expires_at.is_(None),
                                                     ReferralCredit.expires_at > datetime.now(timezone.utc))))
    assert global_available == 2
    assert stats["credits_remaining"] == await _available_total()


async def _available_total() -> int:
    from sqlalchemy import or_
    async with dbm.AsyncSessionLocal() as s:
        return int(await s.scalar(select(func.coalesce(func.sum(ReferralCredit.amount_remaining), 0))
                                  .where(ReferralCredit.amount_remaining > 0,
                                         or_(ReferralCredit.expires_at.is_(None),
                                             ReferralCredit.expires_at > datetime.now(timezone.utc)))) or 0)


async def test_admin_credit_deduction_is_recorded_in_ledger():
    owner = await _user()
    async with dbm.AsyncSessionLocal() as s:
        s.add(ReferralCredit(user_id=owner, referral_id=None, amount_total=4, amount_remaining=4,
                             expires_at=None, reason="seed"))
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        await referral.adjust_credits(s, owner, -3, "chargeback correction")
        await s.commit()
    deductions = [t for t in await _ledger(owner) if t.reason.startswith("admin_referral_credit_deduct")]
    assert [t.amount for t in deductions] == [-3]
    async with dbm.AsyncSessionLocal() as s:
        assert (await referral.user_summary(s, owner))["credits_available"] == 1


# ---------------------------------------------------------------------------
# 7. Referal obuna mukofoti qaytarilishi (grant bog'lanishi, qisman/muddati tugagan, aralash, rollback)
# ---------------------------------------------------------------------------

from app.modules.referral.models import ReferralSubscriptionEvent, ReferralSubscriptionGrant  # noqa: E402


async def _setup_referral_reward(plan_id: int, days: int) -> tuple[uuid.UUID, int, int]:
    """Referral reward (obuna) bilan. (owner_id, sub_id, referral_id) qaytaradi."""
    await _enable_referral_with_plan(plan_id, days, credits=0)
    owner = await _user()
    referred = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        ref = await referral.qualify_referral(s, referred)
        await s.commit()
        ref_id = ref.id
    async with dbm.AsyncSessionLocal() as s:
        grant = (await s.execute(select(ReferralSubscriptionGrant).where(
            ReferralSubscriptionGrant.referral_id == ref_id))).scalar_one()
        return owner, grant.subscription_id, ref_id


async def _grant_row(ref_id: int) -> ReferralSubscriptionGrant:
    async with dbm.AsyncSessionLocal() as s:
        return (await s.execute(select(ReferralSubscriptionGrant).where(
            ReferralSubscriptionGrant.referral_id == ref_id))).scalar_one()


async def _set_window(sub_id: int, start: datetime, end: datetime) -> None:
    async with dbm.AsyncSessionLocal() as s:
        sub = await s.get(UserSubscription, sub_id)
        sub.start_date, sub.end_date = start, end
        await s.commit()


async def _sub_row(sub_id: int) -> UserSubscription:
    async with dbm.AsyncSessionLocal() as s:
        row = await s.get(UserSubscription, sub_id)
        row.start_date = _aware(row.start_date)
        row.end_date = _aware(row.end_date)
        return row


async def _events(ref_id: int) -> list[ReferralSubscriptionEvent]:
    async with dbm.AsyncSessionLocal() as s:
        grant = (await s.execute(select(ReferralSubscriptionGrant).where(
            ReferralSubscriptionGrant.referral_id == ref_id))).scalar_one()
        return list((await s.execute(select(ReferralSubscriptionEvent).where(
            ReferralSubscriptionEvent.grant_id == grant.id))).scalars().all())


async def _user_subs(user_id) -> list[UserSubscription]:
    async with dbm.AsyncSessionLocal() as s:
        rows = (await s.execute(select(UserSubscription).where(UserSubscription.user_id == user_id)
                                .order_by(UserSubscription.id))).scalars().all()
        for r in rows:
            r.start_date, r.end_date = _aware(r.start_date), _aware(r.end_date)
        return list(rows)


async def test_linked_grant_records_exact_window_on_qualify():
    plus = await _plan(SubscriptionTier.PLUS)
    _, sub_id, ref_id = await _setup_referral_reward(plus, 30)
    grant = await _grant_row(ref_id)
    sub = await _sub_row(sub_id)
    assert grant.status == "active"
    assert grant.days == 30
    assert _aware(grant.granted_start) == sub.start_date
    assert _aware(grant.granted_end) == sub.end_date


async def test_mixed_paid_and_referral_void_keeps_paid_subscription_exact():
    """To'lov bilan sotib olingan obuna va referal obunasi bir userda: void faqat referal kunlarini olib tashlaydi."""
    plus = await _plan(SubscriptionTier.PLUS)
    pro = await _plan(SubscriptionTier.PRO)
    owner = await _user()
    paid_id = await _sub_window(owner, pro, start_days=-1, end_days=20)
    before = await _sub_row(paid_id)

    await _enable_referral_with_plan(plus, 30, credits=0)
    referred = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        ref = await referral.qualify_referral(s, referred)
        await s.commit()
        ref_id = ref.id
    grant = await _grant_row(ref_id)
    reward = await _sub_row(grant.subscription_id)
    # Referal obunasi to'lovli obuna tugagach boshlanadi (ustma-ust yozilmaydi)
    assert reward.start_date >= before.end_date - timedelta(seconds=1)

    await _void(ref_id)

    paid_after = await _sub_row(paid_id)
    assert paid_after.start_date == before.start_date
    assert paid_after.end_date == before.end_date
    assert paid_after.is_active is True
    reward_after = await _sub_row(grant.subscription_id)
    assert reward_after.is_active is False
    async with dbm.AsyncSessionLocal() as s:
        active = await entitlements.get_active_subscriptions(s, owner)
    assert [r.id for r in active] == [paid_id]


async def test_mixed_same_plan_void_does_not_touch_paid_same_plan_row():
    plus = await _plan(SubscriptionTier.PLUS)
    owner = await _user()
    paid_id = await _sub_window(owner, plus, start_days=-2, end_days=10)
    before = await _sub_row(paid_id)

    await _enable_referral_with_plan(plus, 20, credits=0)
    referred = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        ref = await referral.qualify_referral(s, referred)
        await s.commit()
        ref_id = ref.id
    await _void(ref_id)

    paid_after = await _sub_row(paid_id)
    assert (paid_after.start_date, paid_after.end_date, paid_after.is_active) == (
        before.start_date, before.end_date, True)


async def test_void_partially_used_reward_keeps_used_days_and_removes_rest():
    plus = await _plan(SubscriptionTier.PLUS)
    owner, sub_id, ref_id = await _setup_referral_reward(plus, 30)
    now = datetime.now(timezone.utc)
    start, end = now - timedelta(days=10), now + timedelta(days=20)
    await _set_window(sub_id, start, end)
    async with dbm.AsyncSessionLocal() as s:
        g = await s.scalar(select(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref_id))
        g.granted_start, g.granted_end = start, end
        await s.commit()

    await _void(ref_id)

    sub = await _sub_row(sub_id)
    assert abs((sub.end_date - now).total_seconds()) < 60            # ishlatilgan 10 kun qoladi
    assert abs((sub.end_date - sub.start_date).total_seconds() - 10 * 86400) < 60
    events = await _events(ref_id)
    assert len(events) == 1
    assert abs(events[0].removed_seconds - 20 * 86400) < 60          # qolgan 20 kun olindi
    async with dbm.AsyncSessionLocal() as s:
        assert await entitlements.get_active_subscriptions(s, owner) == []


async def test_void_expired_reward_removes_nothing_but_records_reversal():
    plus = await _plan(SubscriptionTier.PLUS)
    owner, sub_id, ref_id = await _setup_referral_reward(plus, 30)
    now = datetime.now(timezone.utc)
    start, end = now - timedelta(days=40), now - timedelta(days=10)
    await _set_window(sub_id, start, end)
    async with dbm.AsyncSessionLocal() as s:
        g = await s.scalar(select(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref_id))
        g.granted_start, g.granted_end = start, end
        await s.commit()

    await _void(ref_id)

    sub = await _sub_row(sub_id)
    assert (sub.start_date, sub.end_date) == (start, end)
    events = await _events(ref_id)
    assert len(events) == 1 and events[0].removed_seconds == 0
    assert (await _grant_row(ref_id)).status == "reversed"


async def test_admin_extension_beyond_reward_is_preserved():
    """Admin grant oralig'idan keyin uzaytirgan kunlar void'da SAQLANADI (ularning muddati o'zgarmaydi).

    Grant [now-5, now+25) + admin +15 kun (qator [now-5, now+40)). Void: referal qismi (25 kun)
    olib tashlanadi, admin'ning 15 kuni bo'shliqni yopib, now dan boshlanadi.
    """
    plus = await _plan(SubscriptionTier.PLUS)
    owner, sub_id, ref_id = await _setup_referral_reward(plus, 30)
    now = datetime.now(timezone.utc)
    g_start, g_end = now - timedelta(days=5), now + timedelta(days=25)
    await _set_window(sub_id, g_start, now + timedelta(days=40))   # admin +15 kun
    async with dbm.AsyncSessionLocal() as s:
        g = await s.scalar(select(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref_id))
        g.granted_start, g.granted_end = g_start, g_end
        await s.commit()

    await _void(ref_id)

    rows = await _user_subs(owner)
    active = [r for r in rows if r.is_active]
    assert [r.id for r in active] == [sub_id]                       # bitta qator, admin kunlari ichida
    row = active[0]
    assert abs((row.end_date - (now + timedelta(days=15))).total_seconds()) < TOL
    assert abs(_dur(row) - 20 * 86400) < TOL                        # 5 kun ishlatilgan + 15 kun admin


async def test_duplicate_reversal_rejected_and_single_event():
    plus = await _plan(SubscriptionTier.PLUS)
    _, _, ref_id = await _setup_referral_reward(plus, 15)
    await _void(ref_id)

    with pytest.raises(ValueError):
        await _void(ref_id)

    # Bevosita qayta chaqiruv ham rad etiladi (grant allaqachon reversed)
    async with dbm.AsyncSessionLocal() as s:
        grant = await s.scalar(select(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref_id))
        ref = await s.get(Referral, ref_id)
        with pytest.raises(ValueError):
            await referral._revoke_subscription_grant(s, ref, "again", datetime.now(timezone.utc))
        await s.rollback()
    assert len(await _events(ref_id)) == 1


async def test_legacy_referral_without_grant_link_voids_without_touching_subscriptions():
    """Bog'lanishdan oldin berilgan mukofot: obuna qatori aniqlanmaydi, hech narsa o'chirilmaydi (xavfsiz)."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, sub_id, ref_id = await _setup_referral_reward(plus, 30)
    before = await _sub_row(sub_id)
    async with dbm.AsyncSessionLocal() as s:
        await s.execute(delete(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref_id))
        await s.commit()

    async with dbm.AsyncSessionLocal() as s:
        ref = await s.get(Referral, ref_id)
        result = await referral.void_referral(s, ref, "legacy")
        await s.commit()
    assert result == {"reversed": False, "removed_seconds": 0, "reason": "no_linked_grant"}
    after = await _sub_row(sub_id)
    assert (after.start_date, after.end_date, after.is_active) == (before.start_date, before.end_date, True)


async def test_failure_after_subscription_reversal_rolls_back_everything(monkeypatch):
    """Obuna qaytarilgandan keyin xato bo'lsa: hech qanday o'zgarish saqlanmaydi (get_db rollback)."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, sub_id, ref_id = await _setup_referral_reward(plus, 30)
    before_sub = await _sub_row(sub_id)

    orig = referral._revoke_subscription_grant

    async def failing(db, ref, reason, now):
        await orig(db, ref, reason, now)
        raise RuntimeError("injected failure after reversal")

    monkeypatch.setattr(referral, "_revoke_subscription_grant", failing)
    gen = dbm.get_db()
    session = await gen.__anext__()
    ref = await session.get(Referral, ref_id)
    with pytest.raises(RuntimeError):
        await referral.void_referral(session, ref, "x")
    with pytest.raises(RuntimeError):
        await gen.athrow(RuntimeError("request failed"))

    monkeypatch.setattr(referral, "_revoke_subscription_grant", orig)
    assert (await _grant_row(ref_id)).status == "active"
    assert await _events(ref_id) == []
    after = await _sub_row(sub_id)
    assert (after.start_date, after.end_date, after.is_active) == (
        before_sub.start_date, before_sub.end_date, True)
    async with dbm.AsyncSessionLocal() as s:
        assert (await s.get(Referral, ref_id)).status == referral.STATUS_QUALIFIED


async def test_failure_before_commit_rolls_back_reversal_and_ledger(monkeypatch):
    """void muvaffaqiyatli o'tadi, lekin so'rov commit'dan oldin xato beradi: barchasi qaytadi."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, sub_id, ref_id = await _setup_referral_reward(plus, 30)
    before_sub = await _sub_row(sub_id)

    gen = dbm.get_db()
    session = await gen.__anext__()
    ref = await session.get(Referral, ref_id)
    await referral.void_referral(session, ref, "pending commit")
    with pytest.raises(RuntimeError):
        await gen.athrow(RuntimeError("db connection lost before commit"))

    assert (await _grant_row(ref_id)).status == "active"
    assert await _events(ref_id) == []
    after = await _sub_row(sub_id)
    assert after.end_date == before_sub.end_date
    async with dbm.AsyncSessionLocal() as s:
        assert (await s.get(Referral, ref_id)).status == referral.STATUS_QUALIFIED


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# 8. To'lovli obunalar himoyasi: referal void'da navbatdagi pullik kunlar saqlanadi
# ---------------------------------------------------------------------------

from app.modules.billing.review import grant_subscription  # noqa: E402

TOL = 60  # sekund


async def _purchase(user_id, plan_id: int) -> int:
    """Haqiqiy to'lov yo'li: grant_subscription (bir xil tarif bo'lsa navbatga qo'shadi)."""
    async with dbm.AsyncSessionLocal() as s:
        plan = await s.get(SubscriptionPlan, plan_id)
        sub = await grant_subscription(s, user_id, plan, datetime.now(timezone.utc))
        await s.commit()
        return sub.id


async def _snapshot(user_id) -> dict:
    rows = await _user_subs(user_id)
    return {r.id: (r.plan_id, r.start_date, r.end_date, r.is_active) for r in rows}


def _dur(row: UserSubscription) -> float:
    return (row.end_date - row.start_date).total_seconds()


async def _insert_sub(user_id, plan_id: int, start: datetime, end: datetime) -> int:
    async with dbm.AsyncSessionLocal() as s:
        sub = UserSubscription(user_id=user_id, plan_id=plan_id, start_date=start, end_date=end, is_active=True)
        s.add(sub)
        await s.commit()
        return sub.id


async def _reward_with_purchase(plan_id: int, days: int):
    """Referal mukofoti (days) + uning ORQASIDAN to'lov bilan sotib olingan shu tarif (navbatga)."""
    owner, reward_sub_id, ref_id = await _setup_referral_reward(plan_id, days)
    paid_id = await _purchase(owner, plan_id)
    return owner, reward_sub_id, ref_id, paid_id


async def test_paid_queued_after_reward_moves_up_with_full_duration():
    """Asosiy holat: referal (30 kun) + keyin to'lov bilan 30 kun. Referal void -> to'lov darhol boshlanadi."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id, paid_id = await _reward_with_purchase(plus, 30)
    before = await _sub_row(paid_id)
    reward_before = await _sub_row(reward_id)
    assert abs((before.start_date - reward_before.end_date).total_seconds()) < TOL   # navbatda

    await _void(ref_id)

    paid = await _sub_row(paid_id)
    reward_after = await _sub_row(reward_id)
    assert paid.is_active is True
    assert abs((paid.start_date - datetime.now(timezone.utc)).total_seconds()) < TOL  # darhol boshlanadi
    assert abs((paid.start_date - reward_after.end_date).total_seconds()) < 0.001     # aniq tutashadi (kasr soniya ham)
    assert abs(_dur(paid) - 30 * 86400) < 1                                         # sotib olingan muddat saqlandi
    events = await _events(ref_id)
    assert str(paid_id) in (events[0].shifted_subscription_ids or "").split(",")  # tarixda qayd etilgan
    async with dbm.AsyncSessionLocal() as s:
        assert [r.id for r in await entitlements.get_active_subscriptions(s, owner)] == [paid_id]


async def test_multiple_paid_queued_after_reward_keep_order_and_duration():
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)
    p1 = await _purchase(owner, plus)
    p2 = await _purchase(owner, plus)
    d1 = await _sub_row(p1)
    d2 = await _sub_row(p2)
    assert abs((d2.start_date - d1.end_date).total_seconds()) < TOL

    await _void(ref_id)

    a1, a2 = await _sub_row(p1), await _sub_row(p2)
    assert abs((a2.start_date - a1.end_date).total_seconds()) < TOL                # tartib saqlandi
    assert a1.start_date < a2.start_date
    assert abs(_dur(a1) - 30 * 86400) < 1 and abs(_dur(a2) - 30 * 86400) < 1       # ikkalasi ham to'liq
    assert abs((a1.start_date - datetime.now(timezone.utc)).total_seconds()) < TOL


async def test_partially_used_reward_then_paid_closes_gap_with_full_paid_duration():
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id, paid_id = await _reward_with_purchase(plus, 30)
    now = datetime.now(timezone.utc)
    r_start, r_end = now - timedelta(days=10), now + timedelta(days=20)
    await _set_window(reward_id, r_start, r_end)
    async with dbm.AsyncSessionLocal() as s:
        g = await s.scalar(select(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref_id))
        g.granted_start, g.granted_end = r_start, r_end
        await _set_window_paid(s, paid_id, r_end, r_end + timedelta(days=30))
        await s.commit()

    await _void(ref_id)

    reward = await _sub_row(reward_id)
    assert abs((reward.end_date - now).total_seconds()) < TOL                    # 10 kun ishlatilgan — saqlanadi
    paid = await _sub_row(paid_id)
    assert abs((paid.start_date - now).total_seconds()) < TOL                    # bo'shliq yopildi
    assert abs(_dur(paid) - 30 * 86400) < 1
    events = await _events(ref_id)
    assert abs(events[0].removed_seconds - 20 * 86400) < TOL


async def _set_window_paid(s, sub_id: int, start: datetime, end: datetime) -> None:
    sub = await s.get(UserSubscription, sub_id)
    sub.start_date, sub.end_date = start, end


async def test_expired_reward_does_not_touch_completed_or_following_paid_period():
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)
    now = datetime.now(timezone.utc)
    r_start, r_end = now - timedelta(days=40), now - timedelta(days=10)
    await _set_window(reward_id, r_start, r_end)
    async with dbm.AsyncSessionLocal() as s:
        g = await s.scalar(select(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref_id))
        g.granted_start, g.granted_end = r_start, r_end
        await s.commit()
    paid_id = await _insert_sub(owner, plus, r_end, r_end + timedelta(days=30))
    before = await _snapshot(owner)

    await _void(ref_id)

    assert await _snapshot(owner) == before
    events = await _events(ref_id)
    assert len(events) == 1 and events[0].removed_seconds == 0


async def test_multiple_queued_subscriptions_with_different_plans_keep_order():
    plus = await _plan(SubscriptionTier.PLUS)
    pro = await _plan(SubscriptionTier.PRO)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)
    reward = await _sub_row(reward_id)
    p_plus = await _insert_sub(owner, plus, reward.end_date, reward.end_date + timedelta(days=10))
    p_pro = await _insert_sub(owner, pro, reward.end_date + timedelta(days=10), reward.end_date + timedelta(days=30))

    await _void(ref_id)

    a = await _sub_row(p_plus)
    b = await _sub_row(p_pro)
    assert abs(_dur(a) - 10 * 86400) < 1 and a.plan_id == plus
    assert abs(_dur(b) - 20 * 86400) < 1 and b.plan_id == pro
    assert abs((b.start_date - a.end_date).total_seconds()) < TOL               # PLUS -> PRO tartibi
    assert abs((a.start_date - datetime.now(timezone.utc)).total_seconds()) < TOL


async def test_user_with_only_paid_subscription_is_unchanged_by_unrelated_void():
    pro = await _plan(SubscriptionTier.PRO)
    owner = await _user()
    paid_id = await _insert_sub(owner, pro, datetime.now(timezone.utc) - timedelta(days=1),
                                datetime.now(timezone.utc) + timedelta(days=20))
    before = await _snapshot(owner)
    await _enable_referral(reward_credits=2)          # tarif mukofoti yo'q
    referred = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        ref = await referral.qualify_referral(s, referred)
        await s.commit()
        ref_id = ref.id
    await _void(ref_id)
    assert await _snapshot(owner) == before
    assert paid_id in before


async def test_double_void_does_not_change_any_dates():
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id, paid_id = await _reward_with_purchase(plus, 30)
    await _void(ref_id)
    once = await _snapshot(owner)
    with pytest.raises(ValueError):
        await _void(ref_id)
    assert await _snapshot(owner) == once


async def test_failure_midway_through_shift_rolls_back_all_changes(monkeypatch):
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id, paid_id = await _reward_with_purchase(plus, 30)
    before = await _snapshot(owner)
    before_events = await _events(ref_id)

    orig = referral._shift_queued_chain

    async def failing(*args, **kwargs):
        await orig(*args, **kwargs)
        raise RuntimeError("injected failure after shifting paid subscription")

    monkeypatch.setattr(referral, "_shift_queued_chain", failing)
    gen = dbm.get_db()
    session = await gen.__anext__()
    ref = await session.get(Referral, ref_id)
    with pytest.raises(RuntimeError):
        await referral.void_referral(session, ref, "x")
    with pytest.raises(RuntimeError):
        await gen.athrow(RuntimeError("request failed"))
    monkeypatch.setattr(referral, "_shift_queued_chain", orig)

    assert await _snapshot(owner) == before
    assert await _events(ref_id) == before_events == []
    assert (await _grant_row(ref_id)).status == "active"


async def test_chained_referral_reward_shifts_with_snapshot_and_is_reversible_later():
    """R1 (30k) ustiga R2 (30k) navbatda. R1 void -> R2 oldinga suriladi va snapshoti yangilanadi.
    Keyin R2 void -> faqat R2 ning qolgan kunlari olinadi."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, r1_sub, ref1 = await _setup_referral_reward(plus, 30)
    referred2 = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        ref2 = await referral.qualify_referral(s, referred2)
        await s.commit()
        ref2_id = ref2.id
    g2 = await _grant_row(ref2_id)
    r2 = await _sub_row(g2.subscription_id)
    assert abs((r2.start_date - (await _sub_row(r1_sub)).end_date).total_seconds()) < TOL

    await _void(ref1)

    r2_after = await _sub_row(g2.subscription_id)
    g2_after = await _grant_row(ref2_id)
    assert abs((r2_after.start_date - datetime.now(timezone.utc)).total_seconds()) < TOL
    assert abs((_aware(g2_after.granted_start) - r2_after.start_date).total_seconds()) < 1   # snapshot sinxron
    assert abs((_aware(g2_after.granted_end) - r2_after.end_date).total_seconds()) < 1

    await _void(ref2_id)
    assert await _sub_row(g2.subscription_id) is not None
    async with dbm.AsyncSessionLocal() as s:
        assert await entitlements.get_active_subscriptions(s, owner) == []


async def test_overlapping_paid_different_plan_is_not_moved():
    """Boshqa tarif bilan to'lov darhol boshlanadi (ustma-ust): zanjirga kirmaydi, o'zgarmaydi."""
    plus = await _plan(SubscriptionTier.PLUS)
    pro = await _plan(SubscriptionTier.PRO)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)
    paid_id = await _purchase(owner, pro)
    before = await _sub_row(paid_id)

    await _void(ref_id)

    after = await _sub_row(paid_id)
    assert (after.start_date, after.end_date, after.is_active) == (before.start_date, before.end_date, True)


async def test_paid_after_real_gap_is_not_moved():
    """Referal oxiridan keyin uzilish (bo'shliq) bo'lsa, undan keyingi to'lov zanjirga kirmaydi."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)
    reward = await _sub_row(reward_id)
    gap_start = reward.end_date + timedelta(days=10)
    paid_id = await _insert_sub(owner, plus, gap_start, gap_start + timedelta(days=30))
    before = await _sub_row(paid_id)

    await _void(ref_id)

    after = await _sub_row(paid_id)
    assert (after.start_date, after.end_date, after.is_active) == (before.start_date, before.end_date, True)


# ---------------------------------------------------------------------------
# 9. Parallellik: bir vaqtdagi qualify / purchase / void
#    (SQLite: birinchi yozish tranzaksiyani band qiladi; ikkinchi tranzaksiya o'qishi eski bo'lmasligi kerak)
# ---------------------------------------------------------------------------


async def test_concurrent_qualify_grants_reward_once():
    """Ikki onboarding bir vaqtda: mukofot faqat bir marta berilishi kerak (stale PENDING o'qish xavfi)."""
    await _enable_referral(reward_credits=3)
    owner = await _user()
    referred = await _referred_pair(owner)

    s1 = dbm.AsyncSessionLocal()
    r1 = await referral.qualify_referral(s1, referred)          # birinchi so'rov: commit qilinmagan

    async def second():
        async with dbm.AsyncSessionLocal() as s2:
            r = await referral.qualify_referral(s2, referred)
            await s2.commit()
            return r

    t = asyncio.create_task(second())
    await asyncio.sleep(0.3)
    await s1.commit()
    await s1.close()
    r2 = await asyncio.wait_for(t, 15)

    assert r1 is not None
    assert r2 is None
    assert sum(c.amount_total for c in await _credits(owner)) == 3
    assert len([t for t in await _ledger(owner) if t.reason == "referral_reward"]) == 1


async def test_concurrent_purchase_waits_for_reversal_and_starts_after_it():
    """Void (commit qilinmagan) paytida to'lov sotib olinsa: to'lov ESKI L.end ga emas, void'dan keyingi holatga qarab boshlanishi kerak."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)

    s1 = dbm.AsyncSessionLocal()
    ref = await s1.get(Referral, ref_id)
    await referral.void_referral(s1, ref, "race")                # commit qilinmagan

    async def buy():
        async with dbm.AsyncSessionLocal() as s2:
            plan = await s2.get(SubscriptionPlan, plus)
            sub = await grant_subscription(s2, owner, plan, datetime.now(timezone.utc))
            await s2.commit()
            return sub.id

    t = asyncio.create_task(buy())
    await asyncio.sleep(0.3)
    await s1.commit()
    await s1.close()
    paid_id = await asyncio.wait_for(t, 15)

    paid = await _sub_row(paid_id)
    assert abs((paid.start_date - datetime.now(timezone.utc)).total_seconds()) < TOL
    assert abs(_dur(paid) - 30 * 86400) < 1


async def test_concurrent_void_sees_purchase_committed_before_it():
    """To'lov (commit qilinmagan) paytida void: void to'lovni ko'rib, uni ham oldinga suradi (to'lov yo'qolmaydi)."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)

    s1 = dbm.AsyncSessionLocal()
    plan = await s1.get(SubscriptionPlan, plus)
    await grant_subscription(s1, owner, plan, datetime.now(timezone.utc))   # real yo'l: flush qilinmaydi

    async def void():
        async with dbm.AsyncSessionLocal() as s2:
            ref = await s2.get(Referral, ref_id)
            await referral.void_referral(s2, ref, "race")
            await s2.commit()

    t = asyncio.create_task(void())
    await asyncio.sleep(0.3)
    await s1.commit()
    await s1.close()
    await asyncio.wait_for(t, 15)
    async with dbm.AsyncSessionLocal() as s:
        paid_id = (await s.scalar(select(UserSubscription.id).where(
            UserSubscription.user_id == owner, UserSubscription.plan_id == plus,
            UserSubscription.id != reward_id,
        ).order_by(UserSubscription.id.desc()).limit(1)))

    row = await _sub_row(paid_id)
    assert abs((row.start_date - datetime.now(timezone.utc)).total_seconds()) < TOL
    assert abs(_dur(row) - 30 * 86400) < 1


# ---------------------------------------------------------------------------
# 10. Eslatmalar: sanalar siljiganda takror xabar yo'q, eng dolzarb oyna bir marta
# ---------------------------------------------------------------------------


async def _scan_refs(monkeypatch, sub_ids: set[int], now: datetime) -> list[str]:
    from app.modules.billing import subscription_notifications as sn
    calls: list[tuple[str, str]] = []

    async def fake_emit(db, event, *, user_id, ref, variables=None):
        calls.append((event, ref))
        return 1

    monkeypatch.setattr("app.modules.notifications.service.emit_event", fake_emit)
    async with dbm.AsyncSessionLocal() as s:
        await sn.scan_subscription_events(s, now=now)
    out = []
    for event, ref in calls:
        for sid in sub_ids:
            if ref.startswith(f"sub-{sid}-"):
                out.append(ref)
    return out


async def test_expiry_reminder_sends_only_most_urgent_window(monkeypatch):
    """Obuna 12 soatda tugasa: 3 kunlik va 1 kunlik ikkalasi emas, faqat 1 kunlik xabar yuboriladi."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner = await _user()
    now = datetime.now(timezone.utc)
    sid = await _insert_sub(owner, plus, now - timedelta(days=5), now + timedelta(hours=12))
    refs = await _scan_refs(monkeypatch, {sid}, now)
    assert refs == [f"sub-{sid}-expiring-1"]


async def test_expiry_reminder_keys_are_stable_when_dates_shift(monkeypatch):
    """Sana siljisa ham xabar kaliti (ref) sub-id + oyna bo'yicha bir xil qoladi: DB'dagi idempotency_key
    takror yozuvni bloklaydi. Shuning uchun 3 kunlik xabar ikki marta chiqmaydi."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner = await _user()
    now = datetime.now(timezone.utc)
    sid = await _insert_sub(owner, plus, now - timedelta(days=5), now + timedelta(days=2))
    first = await _scan_refs(monkeypatch, {sid}, now)
    # Siljish: tugash oldinga suriladi, lekin hali 3 kunlik oynada
    async with dbm.AsyncSessionLocal() as s:
        sub = await s.get(UserSubscription, sid)
        sub.end_date = now + timedelta(days=1, hours=12)
        await s.commit()
    second = await _scan_refs(monkeypatch, {sid}, now)
    assert first == [f"sub-{sid}-expiring-3"]
    assert second == [f"sub-{sid}-expiring-3"]          # bir xil ref -> DB unique bilan bloklanadi
    assert len(set(first) | set(second)) == 1


async def test_expired_reminder_once_per_subscription(monkeypatch):
    plus = await _plan(SubscriptionTier.PLUS)
    owner = await _user()
    now = datetime.now(timezone.utc)
    sid = await _insert_sub(owner, plus, now - timedelta(days=10), now - timedelta(hours=2))
    refs = await _scan_refs(monkeypatch, {sid}, now)
    assert refs == [f"sub-{sid}-expired"]


async def test_chained_referral_shift_is_recorded_with_exact_old_and_new_window():
    """Zanjirdagi boshqa referal mukofoti siljisa: eski/yangi oraliq va sababchi void tarixda qayd etiladi,
    muddati o'zgarmaydi."""
    from app.modules.referral.models import ReferralSubscriptionShift
    plus = await _plan(SubscriptionTier.PLUS)
    owner, r1_sub, ref1 = await _setup_referral_reward(plus, 30)
    referred2 = await _referred_pair(owner)
    async with dbm.AsyncSessionLocal() as s:
        ref2 = await referral.qualify_referral(s, referred2)
        await s.commit()
        ref2_id = ref2.id
    g1 = await _grant_row(ref1)
    g2 = await _grant_row(ref2_id)
    before = await _sub_row(g2.subscription_id)
    dur_before = _dur(before)

    await _void(ref1)

    after = await _sub_row(g2.subscription_id)
    assert abs(_dur(after) - dur_before) < 1
    async with dbm.AsyncSessionLocal() as s:
        shifts = (await s.execute(select(ReferralSubscriptionShift).where(
            ReferralSubscriptionShift.grant_id == g2.id))).scalars().all()
    assert len(shifts) == 1
    sh = shifts[0]
    assert sh.caused_by_grant_id == g1.id
    assert sh.subscription_id == g2.subscription_id
    assert abs(_aware(sh.old_start).timestamp() - _aware(before.start_date).timestamp()) < 1
    assert abs(_aware(sh.new_start).timestamp() - _aware(after.start_date).timestamp()) < 1
    assert sh.shift_seconds == round((_aware(before.start_date) - _aware(after.start_date)).total_seconds())


async def test_concurrent_double_void_persists_one_reversal():
    """Ikki parallel void: faqat bittasi saqlanadi; ledger va voqea (event) bir martadan ortiq yozilmaydi."""
    plus = await _plan(SubscriptionTier.PLUS)
    owner, reward_id, ref_id = await _setup_referral_reward(plus, 30)

    s1 = dbm.AsyncSessionLocal()
    await referral.void_referral(s1, await s1.get(Referral, ref_id), "first")   # commit qilinmagan

    async def second():
        async with dbm.AsyncSessionLocal() as s2:
            try:
                await referral.void_referral(s2, await s2.get(Referral, ref_id), "second")
                await s2.commit()
                return "committed"
            except ValueError:
                await s2.rollback()
                return "rejected"

    t = asyncio.create_task(second())
    await asyncio.sleep(0.3)
    await s1.commit()
    await s1.close()
    assert await asyncio.wait_for(t, 15) == "rejected"

    assert len(await _events(ref_id)) == 1
    forfeits = [x for x in await _ledger(owner) if x.reason.startswith("referral_void")]
    assert len(forfeits) <= 1
