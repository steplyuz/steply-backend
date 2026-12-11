import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ReferralCode(Base):
    """Har bir userning noyob referal kodi (lazy yaratiladi)."""

    __tablename__ = "referral_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True, native_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Referral(Base):
    """Taklif qilgan (referrer) va taklif qilingan (referred) user bog'lanishi.

    status: pending -> qualified (onboarding tugagan, mukofot berilgan)
            capped  (referrer limitiga yetgan, mukofot berilmagan)
    """

    __tablename__ = "referrals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    referrer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True, native_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    referred_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True, native_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    qualified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ReferralSettings(Base):
    """Admin boshqaradigan sozlamalar (yagona qator, id=1)."""

    __tablename__ = "referral_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Har bir qualified do'st uchun bonus test kreditlari (0 = yo'q)
    reward_credits: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Kreditlar necha kundan keyin tugaydi (None = tugamaydi)
    credit_expiry_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Tarif mukofoti: qaysi plan va necha kun (0 = yo'q)
    reward_plan_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("subscription_plans.id", ondelete="SET NULL"), nullable=True
    )
    reward_tier_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Bitta referrer necha marta mukofot olishi mumkin (None = cheksiz)
    max_rewards_per_user: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ReferralCredit(Base):
    """Bonus test kreditlari ledger'i. Har bir kredit bitta qualified referral uchun beriladi."""

    __tablename__ = "referral_credits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True, native_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # None = admin qo'lda bergan kredit (referal bilan bog'liq emas)
    referral_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("referrals.id", ondelete="CASCADE"), unique=True, nullable=True
    )
    amount_total: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ReferralSubscriptionGrant(Base):
    """Referal mukofoti orqali berilgan AYNAN obuna kunlari (bog'lanish).

    Har bir qualified referral uchun bitta qator (referral_id UNIQUE). granted_start/granted_end
    — mukofot bergan aniq oraliq (snapshot): void paytida faqat shu oraliqdagi kunlar olinadi,
    admin yoki to'lov bilan qo'shilgan kunlar tegmaydi.
    status: active | reversed (void'da bir marta reversed bo'ladi).
    """

    __tablename__ = "referral_subscription_grants"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'reversed')", name="ck_referral_sub_grant_status"),
        CheckConstraint("granted_end > granted_start", name="ck_referral_sub_grant_window"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    referral_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("referrals.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True, native_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    subscription_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("user_subscriptions.id", ondelete="SET NULL"), index=True, nullable=True
    )
    plan_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("subscription_plans.id", ondelete="SET NULL"), nullable=True
    )
    granted_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    granted_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    reversed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ReferralSubscriptionShift(Base):
    """Obuna qatorining siljishi tarixi: referal bekor qilinganda navbatdagi qatorlar oldinga suriladi.

    caused_by_grant_id — qaysi referal bekor qilinishi siljishni keltirib chiqardi.
    grant_id — agar siljigan qator boshqa referal mukofoti bo'lsa, shu grant (uning snapshot'i ham yangilanadi).
    Muddat (end-start) siljishda o'zgarmaydi; eski va yangi oraliq saqlanadi.
    """

    __tablename__ = "referral_subscription_shifts"
    __table_args__ = (CheckConstraint("shift_seconds > 0", name="ck_referral_sub_shift_positive"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    caused_by_grant_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("referral_subscription_grants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    grant_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("referral_subscription_grants.id", ondelete="SET NULL"), index=True, nullable=True
    )
    subscription_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("user_subscriptions.id", ondelete="SET NULL"), nullable=True
    )
    shift_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    old_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    old_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    new_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    new_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ReferralSubscriptionEvent(Base):
    """Referal obuna kunlari bo'yicha tarix (audit). Har bir grant uchun bitta 'reversal' yozuvi.

    UNIQUE(grant_id, event_type): bir grant ikki marta qaytarilmasligi ma'lumotlar bazasi darajasida kafolatlanadi.
    """

    __tablename__ = "referral_subscription_events"
    __table_args__ = (
        UniqueConstraint("grant_id", "event_type", name="uq_referral_sub_event_once"),
        CheckConstraint("event_type IN ('reversal')", name="ck_referral_sub_event_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    grant_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("referral_subscription_grants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(16), nullable=False)
    removed_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    subscription_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    shifted_subscription_ids: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
