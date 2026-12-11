"""Individual foydalanuvchi limitlari (override), audit jurnali va HTTP darajasidagi admin API testlari.

Ustuvorlik: individual override -> faol pullik obuna tarifi -> FREE tarif.
"""
import os
import tempfile
import types
import uuid
from datetime import datetime, timedelta, timezone

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp}/test_limit_overrides.db"

import pydantic
import pytest
import pytest_asyncio
from fastapi import HTTPException
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.core import database as dbm
from app.core.database import init_db
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User, UserRole
from app.modules.billing import entitlements
from app.modules.billing.free_plan import FreePlanIn, enforce_exam_limit, upsert_free_plan
from app.modules.billing.free_plan_admin import audit_router, free_router, user_router, put_free_plan
from app.modules.billing.limit_overrides import (
    create_override, list_overrides, override_value, revoke_override,
)
from app.modules.billing.models import AdminAuditLog, SubscriptionPlan, SubscriptionTier, UserLimitOverride, UserSubscription
from app.modules.billing.review import grant_subscription
from app.modules.billing.models import AIUsage
from app.main import app

API = "/api/v1"
ADMIN = types.SimpleNamespace(id=None, global_role=UserRole.ADMIN, is_active=True)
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


@pytest_asyncio.fixture
async def free_default():
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**DEFAULT_CFG))
        await s.commit()
    yield


async def _user() -> uuid.UUID:
    async with dbm.AsyncSessionLocal() as s:
        u = User(global_role=UserRole.STUDENT, is_active=True)
        s.add(u)
        await s.commit()
        return u.id


async def _paid_plan(tier=SubscriptionTier.PLUS) -> int:
    async with dbm.AsyncSessionLocal() as s:
        p = SubscriptionPlan(name=f"ov-{uuid.uuid4().hex[:10]}", price=1000, duration_days=30, tier=tier,
                             ai_limit=10, exam_limit=0, included_skills=["READING", "WRITING", "SPEAKING"],
                             ai_enabled=True)
        s.add(p)
        await s.commit()
        return p.id


async def _set(uid, kind, value, expires_at=None, reason="test override"):
    async with dbm.AsyncSessionLocal() as s:
        row = await create_override(db=s, actor=ADMIN, user_id=uid, kind=kind, value=value,
                                    expires_at=expires_at, reason=reason)
        await s.commit()
        return row.id


async def _practice_status(uid, test_id) -> int:
    async with dbm.AsyncSessionLocal() as s:
        try:
            await entitlements.enforce_practice_limit(s, uid, "READING", test_id)
            await s.commit()
            return 200
        except HTTPException as exc:
            return exc.status_code


async def _ai_remaining(uid, feature) -> int:
    async with dbm.AsyncSessionLocal() as s:
        return (await entitlements.get_ai_quota(s, uid, feature=feature))["subscription_remaining"]


# ------------------------------------------------------------- precedence & practice

async def test_practice_override_beats_free_config_and_expires(free_default):
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**{**DEFAULT_CFG, "practice_weekly_limit": 10}))
        await s.commit()
    await _set(uid, "practice_weekly", 1)
    assert await _practice_status(uid, "o-1") == 200
    assert await _practice_status(uid, "o-2") == 429          # override 1 — tarifdan (10) ustun
    past = datetime.now(timezone.utc) + timedelta(seconds=2)
    uid2 = await _user()
    await _set(uid2, "practice_weekly", 1, expires_at=past)
    async with dbm.AsyncSessionLocal() as s:  # muddat o'tkazish: DB'da to'g'ridan-to'g'ri o'zgartirish
        await s.execute(update(UserLimitOverride).where(UserLimitOverride.user_id == uid2).values(
            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        assert await override_value(s, uid2, "practice_weekly") is None
    assert await _practice_status(uid2, "e-1") == 200
    assert await _practice_status(uid2, "e-2") == 200         # tarif 10: muddat tugagach umumiy qoida


async def test_practice_override_applies_to_paid_subscriber():
    uid = await _user()
    plan = await _paid_plan(SubscriptionTier.PLUS)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    assert await _practice_status(uid, "p-1") == 200         # PLUS: cheklanmagan
    await _set(uid, "practice_monthly", 1)
    assert await _practice_status(uid, "p-2") == 429          # individual override pullik foydalanuvchiga ham


async def test_isolation_override_does_not_change_other_users(free_default):
    a, b = await _user(), await _user()
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**{**DEFAULT_CFG, "practice_weekly_limit": 3}))
        await s.commit()
    await _set(a, "practice_weekly", 0)
    assert await _practice_status(a, "iso-a") == 429
    assert await _practice_status(b, "iso-b") == 200
    async with dbm.AsyncSessionLocal() as s:
        assert await override_value(s, b, "practice_weekly") is None


# ------------------------------------------------------------- AI

async def test_writing_override_replaces_and_history_is_kept(free_default):
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**{**DEFAULT_CFG, "ai_limit": 20, "writing_ai_limit": 5}))
        await s.commit()
    assert await _ai_remaining(uid, "writing") == 5
    first = await _set(uid, "writing_ai", 2)
    assert await _ai_remaining(uid, "writing") == 2
    second = await _set(uid, "writing_ai", 50)               # oldingisini almashtiradi
    assert await _ai_remaining(uid, "writing") == 20          # pool 20 dan oshmaydi
    async with dbm.AsyncSessionLocal() as s:
        items = await list_overrides(s, uid)
    by_id = {i["id"]: i for i in items}
    assert by_id[first]["status"] == "revoked"
    assert by_id[second]["status"] == "active"


async def test_writing_override_applies_to_paid_user_and_speaking_unaffected():
    uid = await _user()
    plan = await _paid_plan(SubscriptionTier.PLUS)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    await _set(uid, "writing_ai", 1)
    assert await _ai_remaining(uid, "writing") == 1
    assert await _ai_remaining(uid, "speaking") == 10         # speaking cheklovi yo'q: pool


async def test_ai_pool_override_replaces_total(free_default):
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**{**DEFAULT_CFG, "ai_limit": 4}))
        await s.commit()
    await _set(uid, "ai_pool", 9)
    async with dbm.AsyncSessionLocal() as s:
        q = await entitlements.get_ai_quota(s, uid)
    assert q["monthly_limit"] == 9


# ------------------------------------------------------------- exam

async def test_exam_override_for_paid_user_and_free_user(free_default):
    paid = await _user()
    plan = await _paid_plan(SubscriptionTier.PLUS)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, paid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    await _set(paid, "exam", 0)
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await enforce_exam_limit(s, paid)
        assert exc.value.status_code == 429
    free = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**{**DEFAULT_CFG, "exam_limit": 0}))
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException):
            await enforce_exam_limit(s, free)                  # FREE: 0 -> rad
    await _set(free, "exam", 2)
    async with dbm.AsyncSessionLocal() as s:
        assert await enforce_exam_limit(s, free) is None        # override FREE tarifdan ustun


# ------------------------------------------------------------- paid exam limits (PLUS/PRO)


async def _paid_plan_with_exam_limit(tier=SubscriptionTier.PLUS, exam_limit=None) -> int:
    """Exam limitli pullik tarif yaratadi."""
    async with dbm.AsyncSessionLocal() as s:
        p = SubscriptionPlan(name=f"ov-exam-{uuid.uuid4().hex[:10]}", price=1000, duration_days=30, tier=tier,
                             ai_limit=10, exam_limit=exam_limit, included_skills=["READING", "WRITING", "SPEAKING"],
                             ai_enabled=True)
        s.add(p)
        await s.commit()
        return p.id


_MOCK_REG_SESSION_COUNTER = 10000


async def _mock_registration(user_id, db=None):
    """Mock imtihon registratsiyasi qatori (sanoq uchun). FK tekshiruvlarini vaqtincha o'chiradi.

    Agar db berilsa, shu sessiyada (commit qilinmagan) ishlaydi.
    """
    global _MOCK_REG_SESSION_COUNTER
    _MOCK_REG_SESSION_COUNTER += 1
    from sqlalchemy import text
    user_id_hex = user_id.hex if hasattr(user_id, 'hex') else str(user_id).replace('-', '')
    params = {
        "user_id": user_id_hex,
        "session_id": _MOCK_REG_SESSION_COUNTER,
        "student_id": f"MK{uuid.uuid4().hex[:6]}",
        "exam_access_id": f"access-{uuid.uuid4().hex[:8]}",
        "qr_token": f"qr-{uuid.uuid4().hex[:8]}",
        "dob": datetime.now(timezone.utc).date().isoformat(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    sql = text("""
        INSERT INTO mock_registrations (
            user_id, session_id, mock_exam_id, full_name, student_id,
            exam_access_id, qr_token, age, date_of_birth, gender, region,
            photo_url, status, created_at
        ) VALUES (
            :user_id, :session_id, 'exam-test', 'Test', :student_id,
            :exam_access_id, :qr_token, 20, :dob, 'male', 'tashkent',
            'https://example.com/photo.jpg', 'REGISTERED', :created_at
        )
    """)
    if db is not None:
        await db.execute(text("PRAGMA foreign_keys = OFF"))
        await db.execute(sql, params)
        await db.execute(text("PRAGMA foreign_keys = ON"))
    else:
        async with dbm.AsyncSessionLocal() as s:
            await s.execute(text("PRAGMA foreign_keys = OFF"))
            await s.execute(sql, params)
            await s.execute(text("PRAGMA foreign_keys = ON"))
            await s.commit()


async def test_paid_plan_with_exam_limit_zero_means_unlimited(free_default):
    """Orqaga moslik: pullik tarifda exam_limit=0 cheklanmagan degan ma'no (hech qanday limit qo'llanmaydi)."""
    uid = await _user()
    plan = await _paid_plan_with_exam_limit(SubscriptionTier.PLUS, exam_limit=0)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    # 10 marta chaqirib ham bloklash yo'q
    for _ in range(10):
        async with dbm.AsyncSessionLocal() as s:
            assert await enforce_exam_limit(s, uid) is None


async def test_paid_plan_with_exam_limit_null_means_unlimited(free_default):
    """Pullik tarifda exam_limit=NULL cheklanmagan."""
    uid = await _user()
    plan = await _paid_plan_with_exam_limit(SubscriptionTier.PRO, exam_limit=None)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    for _ in range(10):
        async with dbm.AsyncSessionLocal() as s:
            assert await enforce_exam_limit(s, uid) is None


async def test_paid_plan_with_exam_limit_enforces_the_limit(free_default):
    """Pullik tarifda exam_limit=2 → faqat 2 marta registratsiya, keyin 429."""
    uid = await _user()
    plan = await _paid_plan_with_exam_limit(SubscriptionTier.PLUS, exam_limit=2)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    # Birinchi ikki registratsiya o'tishi kerak
    async with dbm.AsyncSessionLocal() as s:
        assert await enforce_exam_limit(s, uid) is None
    await _mock_registration(uid)
    async with dbm.AsyncSessionLocal() as s:
        assert await enforce_exam_limit(s, uid) is None
    await _mock_registration(uid)
    # Uchinchi registratsiya bloklanadi
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await enforce_exam_limit(s, uid)
        assert exc.value.status_code == 429
        assert "2" in exc.value.detail  # limit soni xabar ichida


async def test_exam_override_beats_paid_plan_limit(free_default):
    """Individual override pullik tarif limitidan ustun."""
    uid = await _user()
    plan = await _paid_plan_with_exam_limit(SubscriptionTier.PLUS, exam_limit=1)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    # Tarif limiti 1, lekin override bilan 10 ga ko'taramiz
    await _set(uid, "exam", 10)
    await _mock_registration(uid)
    await _mock_registration(uid)
    # Ikkita registratsiyadan keyin ham davom etishi kerak (override = 10)
    async with dbm.AsyncSessionLocal() as s:
        assert await enforce_exam_limit(s, uid) is None


async def test_exam_override_zero_blocks_paid_user(free_default):
    """Override=0 pullik foydalanuvchini ham bloklaydi."""
    uid = await _user()
    plan = await _paid_plan_with_exam_limit(SubscriptionTier.PRO, exam_limit=None)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    await _set(uid, "exam", 0)
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await enforce_exam_limit(s, uid)
        assert exc.value.status_code == 429


async def test_entitlements_snapshot_shows_paid_exam_limit(free_default):
    """Admin entitlements snapshot pullik tarif exam limitini ko'rsatadi."""
    from app.modules.billing.free_plan_admin import user_entitlements_snapshot
    uid = await _user()
    plan = await _paid_plan_with_exam_limit(SubscriptionTier.PLUS, exam_limit=5)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        snap = await user_entitlements_snapshot(s, uid)
    assert snap["exam"]["limit"] == 5
    assert snap["exam"]["source"] == "paid"
    assert snap["exam"]["override"] is None


async def test_entitlements_snapshot_shows_unlimited_for_exam_limit_zero(free_default):
    """exam_limit=0 bo'lsa snapshot limit=null (cheklanmagan) ko'rsatadi."""
    from app.modules.billing.free_plan_admin import user_entitlements_snapshot
    uid = await _user()
    plan = await _paid_plan_with_exam_limit(SubscriptionTier.PLUS, exam_limit=0)
    async with dbm.AsyncSessionLocal() as s:
        await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        snap = await user_entitlements_snapshot(s, uid)
    assert snap["exam"]["limit"] is None
    assert snap["exam"]["source"] == "paid"


# ------------------------------------------------------------- revoke, validation, paid protection

async def test_revoke_restores_plan_rule_and_double_revoke_is_conflict(free_default):
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await upsert_free_plan(s, FreePlanIn(**{**DEFAULT_CFG, "practice_weekly_limit": 5}))
        await s.commit()
    oid = await _set(uid, "practice_weekly", 0)
    assert await _practice_status(uid, "rv-1") == 429
    async with dbm.AsyncSessionLocal() as s:
        await revoke_override(db=s, actor=ADMIN, user_id=uid, override_id=oid, reason="ok")
        await s.commit()
    assert await _practice_status(uid, "rv-2") == 200
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await revoke_override(db=s, actor=ADMIN, user_id=uid, override_id=oid, reason="again")
        assert exc.value.status_code == 409


async def test_revoke_wrong_user_is_not_found():
    a, b = await _user(), await _user()
    oid = await _set(a, "practice_monthly", 3)
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await revoke_override(db=s, actor=ADMIN, user_id=b, override_id=oid, reason=None)
        assert exc.value.status_code == 404


async def test_override_creation_does_not_touch_paid_subscription():
    uid = await _user()
    plan = await _paid_plan(SubscriptionTier.PLUS)
    async with dbm.AsyncSessionLocal() as s:
        sub = await grant_subscription(s, uid, await s.get(SubscriptionPlan, plan), datetime.now(timezone.utc))
        await s.commit()
        sid = sub.id
    async with dbm.AsyncSessionLocal() as s:
        before = await s.get(UserSubscription, sid)
        snap = (before.plan_id, before.start_date, before.end_date, before.is_active)
    oid = await _set(uid, "practice_weekly", 1)
    async with dbm.AsyncSessionLocal() as s:
        await revoke_override(db=s, actor=ADMIN, user_id=uid, override_id=oid, reason=None)
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        after = await s.get(UserSubscription, sid)
        assert (after.plan_id, after.start_date, after.end_date, after.is_active) == snap


async def test_override_input_validation():
    from app.modules.billing.free_plan_admin import LimitOverrideIn
    with pytest.raises(pydantic.ValidationError):
        LimitOverrideIn(kind="exam", value=-1, reason="abc")
    with pytest.raises(pydantic.ValidationError):
        LimitOverrideIn(kind="exam", value=1, reason="ab")          # sabab juda qisqa
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await create_override(db=s, actor=ADMIN, user_id=uid, kind="nope", value=1, expires_at=None, reason="xyz")
        assert exc.value.status_code == 422
    async with dbm.AsyncSessionLocal() as s:
        with pytest.raises(HTTPException) as exc:
            await create_override(db=s, actor=ADMIN, user_id=uid, kind="exam", value=1,
                                  expires_at=datetime.now(timezone.utc) - timedelta(days=1), reason="xyz")
        assert exc.value.status_code == 422


# ------------------------------------------------------------- audit

async def test_admin_changes_are_written_to_audit_log(free_default):
    uid = await _user()
    async with dbm.AsyncSessionLocal() as s:
        await put_free_plan(FreePlanIn(**DEFAULT_CFG), db=s, admin=ADMIN)
        await s.commit()
    oid = await _set(uid, "practice_weekly", 2, reason="audit check")
    async with dbm.AsyncSessionLocal() as s:
        await revoke_override(db=s, actor=ADMIN, user_id=uid, override_id=oid, reason="done")
        await s.commit()
    async with dbm.AsyncSessionLocal() as s:
        rows = (await s.execute(select(AdminAuditLog).where(AdminAuditLog.target_user_id == uid)
                                .order_by(AdminAuditLog.id))).scalars().all()
        actions = [r.action for r in rows]
        assert actions == ["limit_override_set", "limit_override_revoked"]
        assert rows[0].actor_id == ADMIN.id and rows[0].payload["reason"] == "audit check"
        free_rows = (await s.execute(select(AdminAuditLog).where(AdminAuditLog.action == "free_plan_updated"))).scalars().all()
        assert free_rows and free_rows[-1].actor_id == ADMIN.id


# ------------------------------------------------------------- authorization

def test_every_new_admin_route_has_role_checker():
    for router in (free_router, user_router, audit_router):
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            checkers = [d for d in route.dependant.dependencies
                        if getattr(d.call, "__qualname__", "").endswith("_checker")]
            assert checkers, f"{route.path} admin rolini tekshirmaydi"


# ------------------------------------------------------------- HTTP integration

@pytest_asyncio.fixture
async def http():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://localhost") as client:
        yield client
    app.dependency_overrides.pop(get_current_user, None)


def _as_user(user_obj):
    app.dependency_overrides[get_current_user] = lambda: user_obj


async def test_http_admin_override_lifecycle(http, free_default):
    uid = await _user()
    _as_user(ADMIN)
    url = f"{API}/admin/billing/users/{uid}/limit-overrides"
    r = await http.post(url, json={"kind": "writing_ai", "value": 7, "reason": "HTTP test sababi"})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    r = await http.get(url)
    assert r.status_code == 200
    assert any(i["id"] == oid and i["status"] == "active" for i in r.json()["items"])
    r = await http.request("DELETE", f"{url}/{oid}", json={"reason": "tugadi"})
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    r = await http.delete(f"{url}/{oid}")
    assert r.status_code == 409
    r = await http.post(url, json={"kind": "bogus", "value": 1, "reason": "xyz sabab"})
    assert r.status_code == 422
    r = await http.post(url, json={"kind": "exam", "value": 1, "reason": "x"})
    assert r.status_code == 422                                # sabab qisqa
    r = await http.get(f"{API}/admin/billing/audit-log", params={"target_user_id": str(uid)})
    assert r.status_code == 200
    actions = [i["action"] for i in r.json()["items"]]
    assert "limit_override_set" in actions and "limit_override_revoked" in actions
    app.dependency_overrides.pop(get_current_user, None)


async def test_http_student_is_forbidden_from_admin_endpoints(http, free_default):
    student = types.SimpleNamespace(id=uuid.uuid4(), global_role=UserRole.STUDENT, is_active=True)
    _as_user(student)
    target = await _user()
    for method, path, body in [
        ("get", f"{API}/admin/billing/free-plan", None),
        ("put", f"{API}/admin/billing/free-plan", DEFAULT_CFG),
        ("post", f"{API}/admin/billing/users/{target}/limit-overrides",
         {"kind": "exam", "value": 1, "reason": "student try"}),
        ("get", f"{API}/admin/billing/audit-log", None),
    ]:
        r = await getattr(http, method)(path, json=body) if body is not None else await getattr(http, method)(path)
        assert r.status_code == 403, (method, path, r.status_code)
    app.dependency_overrides.pop(get_current_user, None)


# ---------------------------------------------------------------------------
# CONCURRENCY TESTS: parallel so'rovlar to'g'ri seriallashishi kerak
# ---------------------------------------------------------------------------
import asyncio


async def test_concurrent_override_creation_serializes():
    """Ikki parallel override yaratish: faqat bittasi active qoladi (oxirgi yangilaydi)."""
    uid = await _user()

    async def create_override_in_session(value: int):
        async with dbm.AsyncSessionLocal() as s:
            result = await create_override(db=s, actor=ADMIN, user_id=uid, kind="exam",
                                           value=value, expires_at=None, reason=f"Concurrent test {value}")
            await s.commit()
            return result

    # Ikki parallel so'rov: ikkalasi ham lock_user qiladi
    results = await asyncio.gather(
        create_override_in_session(10),
        create_override_in_session(20),
        return_exceptions=True,
    )
    # Ikkalasi ham muvaffaqiyatli bo'lishi kerak (tranzaksiya seriallashgani uchun)
    assert all(isinstance(r, UserLimitOverride) for r in results), f"Errors: {results}"
    # Lekin faqat BITTA active bo'lishi kerak
    async with dbm.AsyncSessionLocal() as s:
        active = (await s.execute(select(UserLimitOverride).where(
            UserLimitOverride.user_id == uid,
            UserLimitOverride.kind == "exam",
            UserLimitOverride.revoked_at.is_(None),
        ))).scalars().all()
    assert len(active) == 1, f"Expected 1 active override, got {len(active)}"


async def test_concurrent_revoke_uses_locking():
    """Ikki parallel revoke: oxirgi holat to'g'ri bo'lishi kerak (revoke bo'lgan)."""
    uid = await _user()
    oid = await _set(uid, "exam", 5)

    async def revoke_in_session(tag: str):
        async with dbm.AsyncSessionLocal() as s:
            try:
                await revoke_override(db=s, actor=ADMIN, user_id=uid, override_id=oid, reason=f"Revoke {tag}")
                await s.commit()
                return f"ok:{tag}"
            except HTTPException as e:
                return f"error:{e.status_code}"

    results = await asyncio.gather(revoke_in_session("A"), revoke_in_session("B"), return_exceptions=True)
    # Muhimi: oxirgi holatda override bekor qilingan bo'lishi kerak
    async with dbm.AsyncSessionLocal() as s:
        row = await s.get(UserLimitOverride, oid)
        assert row.revoked_at is not None, "Override bekor qilinmagan qoldi"
    # Kamida bittasi muvaffaqiyatli bo'lishi kerak
    ok_count = sum(1 for r in results if isinstance(r, str) and r.startswith("ok"))
    assert ok_count >= 1, f"At least one should succeed, got: {results}"
