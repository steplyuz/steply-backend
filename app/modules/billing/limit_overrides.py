"""Individual foydalanuvchi limitlari (override) va admin audit jurnali.

Ustuvorlik (barcha joyda bir xil): individual override -> faol pullik obuna -> FREE tarif.
Override qatorlari o'chirilmaydi; bekor qilish tarixda qoladi.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import User
from app.modules.billing.models import AdminAuditLog, UserLimitOverride

KINDS = ("practice_weekly", "practice_monthly", "ai_pool", "writing_ai", "speaking_ai", "exam")
LIMIT_MAX = 100_000


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _lock_user(db: AsyncSession, user_id) -> None:
    """Foydalanuvchi qatorini qulflaydi (limit o'qish-yozish oralig'ida parallel o'zgarishni to'sadi)."""
    await db.execute(update(User).where(User.id == user_id).values(updated_at=User.updated_at))


async def write_audit(db: AsyncSession, actor_id, action: str, target_user_id, payload: Optional[dict]) -> None:
    db.add(AdminAuditLog(actor_id=actor_id, action=action, target_user_id=target_user_id, payload=payload))


async def _active_rows(db: AsyncSession, user_id, kind: str) -> list[UserLimitOverride]:
    rows = (await db.execute(
        select(UserLimitOverride).where(
            UserLimitOverride.user_id == user_id,
            UserLimitOverride.kind == kind,
            UserLimitOverride.revoked_at.is_(None),
        ).order_by(UserLimitOverride.id.desc())
    )).scalars().all()
    now = _now()
    # Muddat solishtiruvi Python'da (SQLite datetime saqlashi bilan xavfsiz).
    return [r for r in rows if r.expires_at is None or _aware(r.expires_at) > now]


async def override_value(db: AsyncSession, user_id, kind: str) -> Optional[int]:
    """Faol individual limit qiymati; yo'q bo'lsa None (umumiy tarif qoidasi ishlaydi)."""
    rows = await _active_rows(db, user_id, kind)
    return int(rows[0].value) if rows else None


async def create_override(
    db: AsyncSession, *, actor, user_id, kind: str, value: int, expires_at: Optional[datetime], reason: str,
) -> UserLimitOverride:
    if kind not in KINDS:
        raise HTTPException(422, f"Noma'lum limit turi: {kind}")
    if not (0 <= int(value) <= LIMIT_MAX):
        raise HTTPException(422, f"Qiymat 0..{LIMIT_MAX} oralig'ida bo'lishi kerak")
    now = _now()
    if expires_at is not None and _aware(expires_at) <= now:
        raise HTTPException(422, "Muddat kelajakda bo'lishi kerak")
    await _lock_user(db, user_id)
    replaced = await _active_rows(db, user_id, kind)
    for old in replaced:
        old.revoked_at = now
        old.revoked_by = actor.id
    row = UserLimitOverride(
        user_id=user_id, kind=kind, value=int(value), expires_at=expires_at,
        reason=reason, created_by=actor.id,
    )
    db.add(row)
    await db.flush()
    await write_audit(db, actor.id, "limit_override_set", user_id, {
        "override_id": row.id, "kind": kind, "value": int(value),
        "expires_at": expires_at.isoformat() if expires_at else None,
        "reason": reason, "replaced_override_ids": [r.id for r in replaced],
    })
    return row


async def revoke_override(db: AsyncSession, *, actor, user_id, override_id: int, reason: Optional[str]) -> UserLimitOverride:
    row = await db.get(UserLimitOverride, override_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(404, "Limit topilmadi")
    if row.revoked_at is not None:
        raise HTTPException(409, "Limit allaqachon bekor qilingan")
    await _lock_user(db, user_id)
    row.revoked_at = _now()
    row.revoked_by = actor.id
    await db.flush()
    await write_audit(db, actor.id, "limit_override_revoked", user_id, {
        "override_id": row.id, "kind": row.kind, "value": row.value, "reason": reason,
    })
    return row


async def list_overrides(db: AsyncSession, user_id) -> list[dict]:
    rows = (await db.execute(
        select(UserLimitOverride).where(UserLimitOverride.user_id == user_id).order_by(UserLimitOverride.id.desc())
    )).scalars().all()
    now = _now()
    out = []
    for r in rows:
        if r.revoked_at is not None:
            status = "revoked"
        elif r.expires_at is not None and _aware(r.expires_at) <= now:
            status = "expired"
        else:
            status = "active"
        out.append({
            "id": r.id, "kind": r.kind, "value": r.value, "status": status,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "reason": r.reason,
            "created_by": str(r.created_by) if r.created_by else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "revoked_at": r.revoked_at.isoformat() if r.revoked_at else None,
            "revoked_by": str(r.revoked_by) if r.revoked_by else None,
        })
    return out
