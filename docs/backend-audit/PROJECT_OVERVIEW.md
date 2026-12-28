# PROJECT OVERVIEW

## What the Application Does

Steply Backend is a production-grade REST API powering an **IELTS mock examination platform** for the Uzbekistan market. It enables:

- Students to register, pay, and sit full IELTS paper-based mock exams (Reading, Listening, Writing, Speaking).
- Students to practice each skill independently with quota limits based on their subscription tier.
- AI-assisted grading for Writing (essay scoring) and Speaking (transcription + rubric-based evaluation).
- Exam centers to organize physical exam sessions, manage registrations, scan paper answer sheets via OMR (Optical Mark Recognition), and produce PDF exam papers.
- Admins to manage content, billing, subscriptions, promo codes, users, and notifications.
- A Telegram bot to deliver OTPs, billing notifications, and admin approval actions.

## Application Name & Branding

- API title: **Mock Center API** (`settings.PROJECT_NAME`)
- Application version: **3.0.0-mvp**
- Domain: **steply.uz**
- Primary language of content and error messages: **Uzbek (O'zbek)**

## Technology Stack

| Layer | Technology |
|---|---|
| Framework | FastAPI 0.128.0 / Starlette 0.50.0 |
| ASGI server | Uvicorn 0.40.0 |
| Database ORM | SQLAlchemy 2.0.45 (async) |
| Database engine | SQLite + aiosqlite (production) / SQLite in-memory (tests) |
| Migrations | Alembic 1.16.1 (38 versions; head: 0037_tier_ai_limits) |
| Data validation | Pydantic 2.12.5 / pydantic-settings 2.13.1 |
| Password hashing | argon2-cffi 25.1.0 (Argon2id, time=2, mem=100 MiB, par=4) |
| JWT | PyJWT 2.10.1 (HS256) |
| Cryptography | cryptography 46.0.5 (Fernet, HMAC) |
| HTTP client | httpx 0.28.1 (async) |
| Rate limiting | slowapi 0.1.9 + limits (memory:// or redis://) |
| AI | OpenAI 2.14.0 (OpenAI-compatible API) |
| Speech-to-text | OpenAI Whisper API / AWS Transcribe / faster-whisper (local) |
| PDF generation | reportlab 4.4.10 |
| OMR | opencv-python-headless 4.13.0.92 + numpy 2.4.3 + pytesseract 0.3.13 |
| File handling | aiofiles 25.1.0, pillow 12.1.1, pypdf 4.1.0, openpyxl 3.1.2 |
| QR codes | qrcode 8.0 |
| Telegram bot | aiogram 3.24.0 / aiohttp 3.13.3 |
| SMS | Eskiz (custom httpx client) |
| Email | Resend API + Gmail OAuth |
| AWS | boto3 >= 1.34 (S3 + Transcribe) |
| Admin panel | fastadmin[sqlalchemy] 0.10.0 |
| Redis (optional) | redis 5.2.1 (rate limiting with multiple workers) |
| Caching | tzdata (timezone database) |

## Main Features

### For Students
1. **Registration** — Phone/SMS OTP, Telegram OIDC, Google Sign-In
2. **Subscriptions** — FREE / PLUS / PRO tiers with per-tier skill access and practice quotas
3. **Mock Exams** — Full IELTS mock (Reading + Listening + Writing + Speaking), timed, with auto-expiry
4. **Practice Mode** — Skill-by-skill practice with weekly/monthly quota enforcement
5. **AI Grading** — Writing essay graded by GPT model; Speaking transcribed (Whisper/AWS/local) and evaluated
6. **Billing** — Order creation, receipt upload (manual), online payment via inPAY, promo codes
7. **Referral** — Referral code system with credit rewards
8. **Notifications** — In-app + email (Resend/Gmail) + SMS notifications
9. **Onboarding** — CEFR assessment quiz, study plan generation

### For Admins
1. **User management** — CRUD, role assignment, subscription grants
2. **Content management** — Reading/Listening/Writing/Speaking test CRUD
3. **Exam session management** — Sessions, registrations, seat tracking, QR codes, paper PDF generation
4. **OMR grading** — Upload scanned answer sheets, automated optical mark recognition
5. **Billing management** — Order approval/rejection, promo code management, financial reports
6. **Notification management** — Templates, broadcast, Gmail OAuth integration
7. **Analytics** — User activity, platform statistics, exam results

## Project Architecture

The application follows a **modular monolith** pattern:

```
app/
├── core/           # Shared infrastructure (database, security, config, etc.)
└── modules/        # Feature modules, each self-contained
    ├── auth/       # Authentication & session management
    ├── users/      # User profile management
    ├── billing/    # Subscriptions, orders, payments, entitlements
    ├── exams/      # Mock exam engine + paper generation + OMR
    │   ├── mock/   # Mock exam lifecycle
    │   ├── paper/  # Exam paper/answer sheet PDF generation
    │   └── auth/   # Exam candidate authentication (separate system)
    ├── tests/      # Skill-specific test content and practice
    │   ├── reading/
    │   ├── listening/
    │   ├── writing/
    │   └── speaking/
    ├── practice/   # Practice mode orchestration
    ├── activity/   # User activity tracking (daily heartbeats)
    ├── analysis/   # Analysis video catalog
    ├── onboarding/ # First-use CEFR assessment and study plan
    ├── referral/   # Referral code system
    ├── notifications/ # Notification templates, channels, delivery
    ├── admin/      # Admin-only endpoints and system settings
    └── fastadmin_panel/ # FastAdmin panel model registrations
```

## File Count Summary

- Python files: **266** (including tests and migrations)
- Test files: **~55**
- Migration files: **38** (0001–0037 + env.py)
- Database tables: **~55**
- API endpoints: **~150+** (across /api/v1 prefix)

## Deployment Model

- Single-process, single-database (SQLite WAL mode) for initial production scale
- Telegram bot optionally co-hosted in the API process (dev) or as a separate process (production)
- Background tasks run inline via FastAPI `BackgroundTasks` (no separate worker)
- Rate limiting: in-memory per process (dev) or Redis-backed (multi-worker production)
