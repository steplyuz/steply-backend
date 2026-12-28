# 02 — Ilova arxitekturasi (Application Architecture)

## Arxitektura namunasi

Monolitik, modulli arxitektura. Har bir modul o'z models/schemas/service/router qatlamlariga ega. Modullar bir-birini import orqali chaqiradi (servis qatlami). Event-driven xabarnomalar `emit_event()` orqali amalga oshiriladi.

```
┌──────────────────────────────────────────────────┐
│                   FastAPI (main.py)               │
│  ┌─────────────┐  ┌────────────┐  ┌────────────┐ │
│  │ Middleware   │→ │  Routers   │→ │ Exceptions │ │
│  │ (CORS,CSRF, │  │  (/api/v1) │  │  Handlers  │ │
│  │ Security)   │  │            │  │            │ │
│  └─────────────┘  └────────────┘  └────────────┘ │
├──────────────────────────────────────────────────┤
│              Service Layer                        │
│  ┌────────┐ ┌──────────┐ ┌──────────┐ ┌───────┐ │
│  │  Auth  │ │ Billing  │ │  Tests   │ │ Exams │ │
│  │Service │ │Entitle-  │ │R/L/W/S   │ │Mock/  │ │
│  │       │ │ments     │ │Services  │ │Paper  │ │
│  └────────┘ └──────────┘ └──────────┘ └───────┘ │
├──────────────────────────────────────────────────┤
│              Data Layer                           │
│  ┌──────────────────┐  ┌───────────────────────┐ │
│  │ SQLAlchemy Async  │  │  File Storage (Local) │ │
│  │ SQLite/PostgreSQL │  │  S3 (audio upload)    │ │
│  └──────────────────┘  └───────────────────────┘ │
├──────────────────────────────────────────────────┤
│              Tashqi xizmatlar                     │
│  ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐ ┌───────┐ │
│  │OpenAI│ │Eskiz │ │inPAY │ │Gmail │ │Resend │ │
│  │  AI  │ │ SMS  │ │Pay   │ │OAuth │ │Email  │ │
│  └──────┘ └──────┘ └──────┘ └──────┘ └───────┘ │
└──────────────────────────────────────────────────┘

   Alohida jarayonlar:
   ┌──────────────────┐  ┌──────────────────────┐
   │  bot.py (aiogram) │  │ process_notifications│
   │  Telegram reg bot │  │ .py (worker)         │
   └──────────────────┘  └──────────────────────┘
```

## FastAPI ilova hayot sikli (Lifespan)

`app/main.py` — 473 qator:
1. **Startup**: `init_db()` (dev/test), Alembic versiya tekshiruvi (prod), Telegram bot (dev)
2. **Shutdown**: Bot to'xtatiladi

## Middleware zanjiri (tartibda)

1. **TrustedHostMiddleware** — Ruxsat etilgan hostlar
2. **CORSMiddleware** — CORS_ORIGINS konfiguratsiyasi
3. **SessionMiddleware** — Starlette sessiyalari (OAuth uchun)
4. **request_id_middleware** — Har so'rovga UUID
5. **admin_guard_middleware** — Admin IP allowlist
6. **csrf_middleware** — Cookie'ga asoslangan mutatsiya uchun CSRF himoya
7. **security_headers_middleware** — Xavfsizlik sarlavhalari

## Exception handlers

| Exception | Javob |
|-----------|-------|
| `AppError` | Strukturalangan xato (code, detail) |
| `RequestValidationError` | 422, maydon xatolari |
| `StarletteHTTPException` | Standart HTTP xato |
| `IntegrityError` | 409, dublikat/FK constraint |
| `OperationalError` | 503, DB ulanish xatosi |
| `SQLAlchemyError` | 500, DB xatosi |
| `Exception` | 500, production'da detail yashiriladi |

## Dependency Injection namunalari

```python
# Auth dependency zanjiri
get_current_user(request) → User
  └─ _resolve_token(request) → JWT token (cookie-first, bearer fallback)
     └─ JWT decode → user_id
        └─ DB: User + UserSession tekshiruvi
           └─ force_password_change blokirovkasi

# Role-based access
require_role("ADMIN", "SUPER_ADMIN") → Depends factory
ensure_force_allowed(user) → SUPER_ADMIN only

# DB session
get_db() → AsyncSession (auto-commit/rollback)
```

## Modul bog'liqliklari

```
auth ← (barcha modullar auth dependency'ga bog'liq)
billing ← tests, exams, practice, referral
  └─ entitlements.py — markaziy kvota tekshiruvi
tests ← exams (mock exam integration)
  ├─ reading, listening → scoring_policy
  ├─ writing → ai_grader, scoring
  └─ speaking → ai_service, transcription, ai_grader
exams ← tests (skill test IDlari)
  └─ mock → finalize → tests (ball hisoblash)
notifications ← billing, referral, auth (hodisa chiqarish)
practice ← billing (kvota), tests (baholash)
referral ← billing (obuna), notifications (hodisa)
onboarding ← billing (timezone), OpenAI (reja)
activity — mustaqil (heartbeat)
```

## Muhim arxitektura qarorlari

1. **Cookie-first auth**: JWT token httpOnly cookie'da, Bearer fallback (mobile)
2. **Tiered entitlements**: Markaziy `entitlements.py` barcha kvota/ruxsatlarni boshqaradi
3. **Background AI**: Speaking va Writing AI baholash BackgroundTasks orqali
4. **Dual enrollment**: Mock exam = registration + purchase (ikki yo'l)
5. **Atomic operations**: Conditional UPDATE orqali race condition himoyasi (SQLite-safe)
6. **Event-driven notifications**: `emit_event()` → rules → templates → channels
7. **Private file storage**: Magic-byte validatsiya, path traversal himoya
8. **Worker process**: `process_notifications.py` alohida systemd servis
9. **Multi-provider STT**: OpenAI Whisper / local faster-whisper / AWS Transcribe
10. **Paper versioning mixin**: Reading/Listening umumiy PaperVersionedExamMixin
