"""Referal tizimi: kod, bog'lash (ro'yxatdan o'tishda), mukofot (onboarding tugaganda), bonus kreditlar."""
from __future__ import annotations

import secrets
import string
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.billing.models import BalanceTransaction, SubscriptionPlan, UserSubscription
from app.modules.referral.models import (
    Referral, ReferralCode, ReferralCredit, ReferralSettings, ReferralSubscriptionEvent, ReferralSubscriptionGrant,
    ReferralSubscriptionShift,
)

STATUS_PENDING = "pending"
STATUS_QUALIFIED = "qualified"
STATUS_CAPPED = "capped"
STATUS_VOIDED = "voided"  # admin bekor qilgan: kreditlari nolga tushadi

GRANT_ACTIVE = "active"
GRANT_REVERSED = "reversed"
EVENT_REVERSAL = "reversal"

_ALPHABET = string.ascii_uppercase + string.digits


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _record(db: AsyncSession, user_id: uuid.UUID, amount: int, reason: str, reference_id: str | None) -> None:
    """Bonus kredit o'zgarishini balans tarixiga (balance_transactions) yozadi: har bir o'zgarish qayd etiladi."""
    db.add(BalanceTransaction(user_id=user_id, amount=amount, reason=reason[:100], reference_id=reference_id))


async def get_settings(db: AsyncSession) -> ReferralSettings:
    row = await db.get(ReferralSettings, 1)
    if row is None:
        row = ReferralSettings(id=1, enabled=False, reward_credits=0, reward_tier_days=0)
        db.add(row)
        await db.flush()
    return row


async def ensure_code(db: AsyncSession, user_id: uuid.UUID) -> str:
    existing = await db.scalar(select(ReferralCode.code).where(ReferralCode.user_id == user_id))
    if existing:
        return existing
    for _ in range(10):
        code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        taken = await db.scalar(select(ReferralCode.id).where(ReferralCode.code == code))
        if taken is None:
            db.add(ReferralCode(user_id=user_id, code=code))
            await db.flush()
            return code
    raise RuntimeError("Referal kod yaratib bo'lmadi")


async def attach_referral(db: AsyncSession, referred_id: uuid.UUID, raw_code: str | None) -> Referral | None:
    """Ro'yxatdan o'tishda chaqiriladi. Noto'g'ri kod jim e'tiborsiz qoldiriladi (ro'yxatdan o'tish buzilmasin)."""
    if not raw_code:
        return None
    settings = await get_settings(db)
    if not settings.enabled:
        return None
    referrer_id = await db.scalar(select(ReferralCode.user_id).where(ReferralCode.code == raw_code.strip().upper()))
    if referrer_id is None or referrer_id == referred_id:
        return None
    if await db.scalar(select(Referral.id).where(Referral.referred_id == referred_id)) is not None:
        return None
    ref = Referral(referrer_id=referrer_id, referred_id=referred_id, status=STATUS_PENDING)
    db.add(ref)
    await db.flush()
    return ref


async def qualify_referral(db: AsyncSession, referred_id: uuid.UUID) -> Referral | None:
    """Taklif qilingan user to'liq ro'yxatdan o'tganda (onboarding tugaganda) chaqiriladi.

    Faqat bir marta mukofot beradi.

    Race condition himoyasi: referral qatori `with_for_update()` bilan qulflanadi.
    Parallel ikki onboarding so'rovi bir vaqtda kelsa, biri qulfni oladi va
    statusni o'zgartiradi; ikkinchisi qulfni olganda status allaqachon PENDING emas —
    shuning uchun mukofot ikki marta berilmaydi.
    SQLite'da FOR UPDATE hint'i ishlamaydi, lekin WAL + busy_timeout
    yozuv ziddiyatlarini seriallashtiradi; PostgreSQL'ga o'tilganda to'liq himoya.
    """
    # Referral qatorini atomik band qilamiz — status PENDING bo'lgandagina
    ref = (await db.execute(
        select(Referral)
        .where(Referral.referred_id == referred_id, Referral.status == STATUS_PENDING)
        .with_for_update(skip_locked=True)
    )).scalar_one_or_none()
    if ref is None:
        # Yo'q (hech qachon ro'yxatdan o'tmagan) yoki boshqa so'rov allaqachon qayta ishlayapti
        return None
    settings = await get_settings(db)
    if not settings.enabled:
        return None

    now = _now()
    # Atomik claim: shartli UPDATE (PENDING -> QUALIFIED) g'olibni bazaning o'zida aniqlaydi.
    # Eslatma: with_for_update(skip_locked) SQLite'da ishlamaydi; shu sababli faqat o'qish yetarli emas.
    claim = await db.execute(
        update(Referral)
        .where(Referral.id == ref.id, Referral.status == STATUS_PENDING)
        .values(status=STATUS_QUALIFIED, qualified_at=now)
        .execution_options(synchronize_session=False)
    )
    if claim.rowcount != 1:
        return None                      # boshqa so'rov allaqachon qualify qildi
    # Referrer qatorini qulflaymiz: obuna sanalarini o'qish-yozish oralig'ida boshqa jarayon o'zgartirmasin.
    await db.execute(update(User).where(User.id == ref.referrer_id).values(updated_at=User.updated_at))
    if settings.max_rewards_per_user is not None:
        # Cap: bir vaqtda ikki xil taklif qilingan user cap'dan oshib ketmasin (qulf ostida hisoblanadi).
        done = await db.scalar(
            select(func.count(Referral.id)).where(
                Referral.referrer_id == ref.referrer_id, Referral.status == STATUS_QUALIFIED,
                Referral.id != ref.id,
            )
        ) or 0
        if done >= settings.max_rewards_per_user:
            ref.status = STATUS_CAPPED
            await db.flush()
            return ref

    if settings.reward_credits > 0:
        expires = now + timedelta(days=settings.credit_expiry_days) if settings.credit_expiry_days else None
        db.add(ReferralCredit(
            user_id=ref.referrer_id,
            referral_id=ref.id,
            amount_total=settings.reward_credits,
            amount_remaining=settings.reward_credits,
            expires_at=expires,
        ))
        await _record(db, ref.referrer_id, settings.reward_credits, "referral_reward", f"referral-{ref.id}")

    if settings.reward_tier_days > 0 and settings.reward_plan_id:
        sub = await _grant_subscription(db, ref.referrer_id, settings.reward_plan_id, settings.reward_tier_days, now)
        if sub is not None:
            # Aniq bergan oraliqni saqlaymiz: void paytida faqat shu kunlar qaytariladi.
            db.add(ReferralSubscriptionGrant(
                referral_id=ref.id, user_id=ref.referrer_id, subscription_id=sub.id, plan_id=sub.plan_id,
                granted_start=sub.start_date, granted_end=sub.end_date,
                days=settings.reward_tier_days, status=GRANT_ACTIVE,
            ))
            await db.flush()

    ref.status = STATUS_QUALIFIED
    ref.qualified_at = now
    await db.flush()
    from app.modules.notifications.service import emit_event
    await emit_event(
        db, "referral_rewarded", user_id=ref.referrer_id, ref=f"referral-{ref.id}",
        variables={"credits": str(settings.reward_credits)},
    )
    return ref


async def _grant_subscription(
    db: AsyncSession, user_id: uuid.UUID, plan_id: int, days: int, now: datetime,
) -> UserSubscription | None:
    """Mavjud obuna tugagach davom etadigan qilib qo'shadi (obunalar ustma-ust yozilmaydi).

    Yaratilgan obunani qaytaradi (bog'lanish uchun). Tarif topilmasa None.
    """
    plan = await db.get(SubscriptionPlan, plan_id)
    if plan is None:
        return None
    latest_end = await db.scalar(
        select(func.max(UserSubscription.end_date)).where(
            UserSubscription.user_id == user_id, UserSubscription.is_active.is_(True)
        )
    )
    start = max(now, _aware(latest_end)) if latest_end else now
    sub = UserSubscription(
        user_id=user_id, plan_id=plan_id, start_date=start,
        end_date=start + timedelta(days=days), is_active=True,
    )
    db.add(sub)
    await db.flush()
    return sub


async def _revoke_subscription_grant(db: AsyncSession, ref: Referral, reason: str, now: datetime) -> dict:
    """Referal bergan obuna kunlarini qaytaradi. Faqat shu referralning AYNAN oralig'i olinadi.

    Qoidalar:
    - Grant allaqachon reversed bo'lsa — ValueError (takroriy qaytarish yo'q). Holat o'tishi shartli UPDATE
      bilan atomik: parallel so'rovlardan faqat bittasi g'olib bo'ladi.
    - Olinadigan oraliq: [max(now, grant_start, sub_start), min(grant_end, sub_end)). O'tgan (ishlatilgan)
      kunlar saqlanadi; muddati tugagan mukofot uchun hech narsa olinmaydi.
    - Obunaga boshqa manbadan qo'shilgan kunlar (admin uzaytirishi, grant oralig'idan tashqari qism) saqlanadi:
      qolgan qism yangi qator sifatida qayta yaratiladi.
    - To'lov bilan sotib olingan obunalar bu funksiyada umuman o'zgartirilmaydi (ular grant bilan bog'lanmagan).
    Har bir qaytarish ReferralSubscriptionEvent'da yoziladi (UNIQUE grant_id+event_type).
    """
    grant = (await db.execute(
        select(ReferralSubscriptionGrant).where(ReferralSubscriptionGrant.referral_id == ref.id).with_for_update()
    )).scalar_one_or_none()
    if grant is None:
        # Tarif mukofoti bo'lmagan yoki bog'lanishdan oldingi (legacy) referal.
        return {"reversed": False, "removed_seconds": 0, "reason": "no_linked_grant"}

    claimed = await db.execute(
        update(ReferralSubscriptionGrant)
        .where(ReferralSubscriptionGrant.id == grant.id, ReferralSubscriptionGrant.status == GRANT_ACTIVE)
        .values(status=GRANT_REVERSED, reversed_at=now)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise ValueError("Obuna mukofoti allaqachon qaytarilgan")

    removed_start = removed_end = None
    removed_seconds = 0
    shifted_ids: list[int] = []
    sub = await db.get(UserSubscription, grant.subscription_id) if grant.subscription_id else None
    if sub is not None and sub.is_active:
        s_start, s_end = _aware(sub.start_date), _aware(sub.end_date)
        g_start, g_end = _aware(grant.granted_start), _aware(grant.granted_end)
        r_start = max(now, g_start, s_start)
        r_end = min(g_end, s_end)
        if r_end > r_start:
            removed_start, removed_end = r_start, r_end
            shift = r_end - r_start                       # aniq farq (int() qilmaymiz: kasr soniya yo'qolmasin)
            removed_seconds = round(shift.total_seconds())
            # 1) Bog'langan qator: olib tashlangan oraliq chiqib ketadi; qolgan qismlar (o'tgan va
            #    grant'dan keyingi admin kunlari) bitta qatorda birlashadi. Qator to'liq bo'shasa o'chiriladi.
            new_end = s_end - shift
            if new_end > s_start:
                sub.end_date = new_end
            else:
                sub.is_active = False
            # 2) Shu qatorga ketma-ket navbatdagi obunalar (to'lovli va boshqa) xuddi shu miqdorga oldinga suriladi:
            #    muddatlari va tartibi o'zgarmaydi, to'lovli kirish uzilmaydi.
            shifted_ids = await _shift_queued_chain(
                db, sub.user_id, s_end, shift, exclude_id=sub.id, caused_by_grant_id=grant.id,
            )

    db.add(ReferralSubscriptionEvent(
        grant_id=grant.id, event_type=EVENT_REVERSAL,
        removed_start=removed_start, removed_end=removed_end, removed_seconds=removed_seconds,
        subscription_id=grant.subscription_id,
        shifted_subscription_ids=",".join(str(i) for i in shifted_ids) or None,
        reason=(reason or "")[:200],
    ))
    await db.flush()
    return {
        "reversed": True,
        "removed_seconds": removed_seconds,
        "shifted_subscription_ids": shifted_ids,
        "reason": "ok",
    }


async def _shift_queued_chain(
    db: AsyncSession, user_id: uuid.UUID, anchor: datetime, shift: timedelta, exclude_id: int | None,
    caused_by_grant_id: int,
) -> list[int]:
    """`anchor` vaqtidan boshlanib, uzluksiz (bir-biriga tutashgan) navbatdagi faol obunalarni `shift`ga oldinga suradi.

    - Faqat anchor'dan boshlanadigan zanjir suriladi; uzilishda to'xtaydi (aloqasi yo'q obunalarga tegilmaydi).
    - Har bir qator muddatini saqlaydi (start va end birdek siljiydi), tartib o'zgarmaydi.
    - Shu qatorga bog'langan faol referal grant'ining snapshot'i ham sinxron suriladi (keyingi void to'g'ri ishlashi uchun).
    - Qaytaradi: suriladigan qator id'lari.
    """
    tol = timedelta(seconds=1)
    rows = (await db.execute(
        select(UserSubscription).where(UserSubscription.user_id == user_id, UserSubscription.is_active.is_(True))
    )).scalars().all()
    rows = sorted(rows, key=lambda r: (_aware(r.start_date), r.id))
    cursor = _aware(anchor)
    shifted: list[int] = []
    for row in rows:
        if row.id == exclude_id:
            continue
        start, end = _aware(row.start_date), _aware(row.end_date)
        if start < cursor - tol:
            continue                      # anchor'dan oldin
        if start > cursor + tol:
            break                         # uzilish: zanjir tugadi
        row.start_date = start - shift
        row.end_date = end - shift
        cursor = end
        shifted.append(row.id)
        grants = (await db.execute(select(ReferralSubscriptionGrant).where(
            ReferralSubscriptionGrant.subscription_id == row.id,
            ReferralSubscriptionGrant.status == GRANT_ACTIVE,
        ))).scalars().all()
        for g in grants:
            g.granted_start = _aware(g.granted_start) - shift
            g.granted_end = _aware(g.granted_end) - shift
        # Tarix: har bir siljish eski/yangi oraliq bilan yoziladi (boshqa referal mukofoti ham bo'lsa, u ham).
        db.add(ReferralSubscriptionShift(
            caused_by_grant_id=caused_by_grant_id,
            grant_id=grants[0].id if grants else None,
            subscription_id=row.id,
            shift_seconds=round(shift.total_seconds()),
            old_start=start, old_end=end,
            new_start=row.start_date, new_end=row.end_date,
        ))
    if shifted:
        await db.flush()
    return shifted


def _available_credits_filter(user_id: uuid.UUID, now: datetime):
    return (
        ReferralCredit.user_id == user_id,
        ReferralCredit.amount_remaining > 0,
        or_(ReferralCredit.expires_at.is_(None), ReferralCredit.expires_at > now),
    )


async def consume_bonus_credit(db: AsyncSession, user_id: uuid.UUID) -> bool:
    """Limit tugaganda chaqiriladi. Eng tez tugaydigan kreditdan bittasini sarflaydi."""
    row = (await db.execute(
        select(ReferralCredit)
        .where(*_available_credits_filter(user_id, _now()))
        .order_by(ReferralCredit.expires_at.is_(None), ReferralCredit.expires_at, ReferralCredit.id)
        .limit(1)
        .with_for_update()
    )).scalar_one_or_none()
    if row is None:
        return False
    row.amount_remaining -= 1
    await db.flush()
    await _record(db, user_id, -1, "referral_credit_used", f"referral-credit-{row.id}")
    return True


async def user_summary(db: AsyncSession, user_id: uuid.UUID) -> dict:
    settings = await get_settings(db)
    code = await ensure_code(db, user_id)
    rows = (await db.execute(
        select(Referral.status, func.count(Referral.id))
        .where(Referral.referrer_id == user_id)
        .group_by(Referral.status)
    )).all()
    counts = {s: n for s, n in rows}
    credits = await db.scalar(
        select(func.coalesce(func.sum(ReferralCredit.amount_remaining), 0))
        .where(*_available_credits_filter(user_id, _now()))
    ) or 0
    return {
        "code": code,
        "enabled": settings.enabled,
        "invited": sum(counts.values()),
        "pending": counts.get(STATUS_PENDING, 0),
        "qualified": counts.get(STATUS_QUALIFIED, 0),
        "capped": counts.get(STATUS_CAPPED, 0),
        "credits_available": int(credits),
        "reward": {"credits": settings.reward_credits, "tier_days": settings.reward_tier_days},
    }


async def adjust_credits(db: AsyncSession, user_id: uuid.UUID, delta: int, reason: str) -> int:
    """Admin: bonus kreditni qo'shadi (delta>0) yoki ayiradi (delta<0, FIFO). Yetmasa ValueError."""
    if delta == 0:
        raise ValueError("delta 0 bo'lmasligi kerak")
    if delta > 0:
        row = ReferralCredit(
            user_id=user_id, referral_id=None, amount_total=delta, amount_remaining=delta,
            expires_at=None, reason=reason[:200],
        )
        db.add(row)
        await db.flush()
        await _record(db, user_id, delta, f"admin_referral_credit_grant: {reason}", f"referral-credit-{row.id}")
        return delta
    need = -delta
    rows = (await db.execute(
        select(ReferralCredit)
        .where(*_available_credits_filter(user_id, _now()))
        .order_by(ReferralCredit.id)
        .with_for_update()
    )).scalars().all()
    available = sum(r.amount_remaining for r in rows)
    if available < need:
        raise ValueError(f"Yetarli bonus kredit yo'q (mavjud: {available}, so'ralgan: {need})")
    left = need
    for row in rows:
        if left == 0:
            break
        step = min(row.amount_remaining, left)
        row.amount_remaining -= step
        left -= step
    await db.flush()
    await _record(db, user_id, -need, f"admin_referral_credit_deduct: {reason}", None)
    return need


async def void_referral(db: AsyncSession, ref: Referral, reason: str) -> dict:
    """Admin: referalni bekor qiladi.

    - Shu referaldan berilgan qolgan bonus kreditlar nolga tushadi (allaqachon sarflanganlar qaytmaydi).
    - Shu referral bergan obuna kunlari (faqat o'sha oraliq) qaytariladi; boshqa manbalar tegilmaydi.
    Hammasi chaqiruvchi tranzaksiyasida: xatoda get_db() barchasini rollback qiladi.
    """
    # Referrer qatorini qulflaymiz, so'ng holatni yangidan o'qiymiz (parallel void/purchase bilan seriallashish).
    await db.execute(update(User).where(User.id == ref.referrer_id).values(updated_at=User.updated_at))
    await db.refresh(ref)
    if ref.status == STATUS_VOIDED:
        # Ikkinchi bekor qilish kreditlarni ikki marta "yo'qotilgan" deb yozmasin.
        raise ValueError("Referal allaqachon bekor qilingan")
    now = _now()
    ref.status = STATUS_VOIDED
    rows = (await db.execute(select(ReferralCredit).where(ReferralCredit.referral_id == ref.id))).scalars().all()
    forfeited = 0
    for row in rows:
        # Faqat hali amalda bo'lgan (muddati tugamagan) qoldiq yo'qotiladi; muddati tugagani allaqachon yo'q.
        if row.amount_remaining > 0 and (row.expires_at is None or _aware(row.expires_at) > now):
            forfeited += row.amount_remaining
        row.amount_remaining = 0
        row.reason = f"void: {reason}"[:200]
    await db.flush()
    if forfeited > 0:
        await _record(db, ref.referrer_id, -forfeited, f"referral_void: {reason}", f"referral-{ref.id}")
    return await _revoke_subscription_grant(db, ref, reason, now)
