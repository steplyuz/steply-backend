# ARCHITECTURE

## System Architecture

The backend is a **modular FastAPI monolith** running on a single SQLite database (WAL mode) with an optional Redis for distributed rate limiting. The architecture is intentionally simple for the current scale, with clean separation between modules.

```
                           ┌─────────────────────────────────┐
                           │         FastAPI Application      │
                           │                                  │
  Browser/Mobile ─────────►  Middleware Stack                │
  Telegram Bot ───────────►  ┌────────────────────────────┐  │
  Admin Panel ────────────►  │ TrustedHost                │  │
                           │  │ CORS                       │  │
                           │  │ SessionMiddleware          │  │
                           │  │ Request-ID                 │  │
                           │  │ Admin Guard                │  │
                           │  │ CSRF                       │  │
                           │  │ Security Headers           │  │
                           │  └────────────────────────────┘  │
                           │                                  │
                           │  Router Layer (/api/v1/*)        │
                           │  ┌──────┐ ┌──────┐ ┌──────┐    │
                           │  │auth  │ │billing│ │exams │    │
                           │  │users │ │tests  │ │admin │... │
                           │  └──────┘ └──────┘ └──────┘    │
                           │                                  │
                           │  Service Layer                   │
                           │  Business logic + entitlements   │
                           │                                  │
                           │  Database Layer                  │
                           │  SQLAlchemy async + Alembic      │
                           └────────────┬────────────────────┘
                                        │
                           ┌────────────▼────────────────────┐
                           │       SQLite (WAL mode)          │
                           │       ~55 tables                 │
                           └─────────────────────────────────┘
```

## Application Startup Process

**File: `app/main.py:127-173`**

1. `configure_logging()` — sets up Python logging (DEBUG for steply.*, WARNING for httpx/httpcore)
2. FastAdmin env vars set (before import)
3. FastAPI app created with conditional docs (disabled in production)
4. Middleware registered (TrustedHost → CORS → Session → Request-ID → Admin Guard → CSRF → Security Headers)
5. Static files mounted at `/static`, FastAdmin at `/admin`
6. All routers registered under `/api/v1`
7. `lifespan()` on startup:
   - `init_db()` (dev: Alembic upgrade head) OR `_verify_production_schema()` (prod: schema version check)
   - Optionally starts Telegram bot as a background asyncio task

## Dependency Injection

FastAPI's `Depends()` system is used for:
- `get_db()` — yields an `AsyncSession`, commits on success, rolls back on exception
- `get_current_user()` — resolves access token (cookie > Bearer header), validates JWT, checks session in DB
- `get_current_user_optional()` — same but returns `None` if unauthenticated
- `require_role(*roles)` — factory that returns a checker depending on `get_current_user`
- `verify_internal_token()` — validates `X-Internal-Token` header for bot→API calls
- Service classes instantiated inline: `AuthService(db)`, etc.

## Routing System

All routes are prefixed `/api/v1`. The routers are grouped logically:

| Prefix | File | Description |
|---|---|---|
| `/auth` | `auth/router.py` | Phone, Telegram, Google auth |
| `/users` | `users/router.py` | User profile |
| `/billing` | `billing/router.py` | Plans, orders, payments |
| `/admin/billing` | `billing/router.py` (admin_router) | Admin billing mgmt |
| `/admin/billing/plans`, etc. | Multiple admin files | Admin sub-resources |
| `/mock-exams` | `exams/mock/router.py` | Mock exam CRUD + lifecycle |
| `/mock-exams` (public) | `exams/mock/public_router.py` | Public exam listing |
| `/apply` | `exams/mock/apply_router.py` | Public registration form |
| `/exams-auth` | `exams/auth/router.py` | Candidate login (separate JWT) |
| `/exams` | `exams/auth/router.py` (exams_router) | Candidate exam access |
| `/reading` | `tests/reading/router.py` | Reading test practice |
| `/listening` | `tests/listening/router.py` | Listening test practice |
| `/writing` | `tests/writing/router.py` | Writing practice + grading |
| `/speaking` | `tests/speaking/router.py` | Speaking practice + AI |
| `/overall` | `tests/overall/router.py` | Combined result views |
| `/practice` | `practice/router.py` | Practice quota + dispatch |
| `/admin` | `admin/router.py` | User management |
| `/admin/stats` | `admin/stats_router.py` | Platform statistics |
| `/activity` | `activity/router.py` | Activity heartbeat |
| `/analysis` | `analysis/router.py` | Analysis videos |
| `/onboarding` | `onboarding/router.py` | First-use onboarding |
| `/referral` | `referral/router.py` | Referral codes |
| `/notifications` | `notifications/router.py` | Notification inbox |
| `/admin/notifications` | `notifications/router.py` (admin) | Admin notification mgmt |

## Module Responsibilities

### `app/core/`
| File | Responsibility |
|---|---|
| `config.py` | Pydantic settings from env, production safety validators |
| `database.py` | SQLAlchemy async engine, session factory, `get_db()`, SQLite WAL setup |
| `security.py` | Argon2id hashing, JWT create/decode, ISSUER/AUDIENCE constants |
| `keys.py` | HMAC-based key derivation for domain separation (OTP, Fernet, PKCE) |
| `refresh_rotation.py` | Refresh token rotation algorithm, stolen token detection |
| `csrf.py` | Origin/Sec-Fetch-Site CSRF middleware |
| `rate_limit.py` | slowapi Limiter, IP extraction (proxy-aware) |
| `throttle.py` | FailureThrottle (N failures → block for window) backed by limits storage |
| `internal_auth.py` | `X-Internal-Token` header validator (constant-time compare) |
| `file_storage.py` | Private file helpers (path containment, random names, suffix check) |
| `captcha.py` | Cloudflare Turnstile verification |
| `media.py` | Public media URL generation (MEDIA_DOMAIN) |
| `paths.py` | STATIC_DIR, PRIVATE_DIR path constants |
| `id_generator.py` | MockExam ID generator (`MK-DDMMYY-NNN` format) |
| `clock.py` | `utcnow()` helper (testable) |
| `mixins.py` | SQLAlchemy TimestampMixin (created_at, updated_at) |
| `models_registry.py` | Imports all model modules to register them in SQLAlchemy metadata |
| `errors.py` | `AppError` exception, `make_code()` for stable error codes |
| `logging.py` | Structured logging setup |

### `app/modules/auth/`
Handles all user identity: phone/password registration, OTP verification, Telegram OIDC (Authorization Code + PKCE), Google Sign-In (popup), session lifecycle, refresh rotation, password management.

### `app/modules/billing/`
Subscription tiers (FREE/PLUS/PRO), order lifecycle (PENDING → UNDER_REVIEW → PAID/REJECTED), inPAY online payment, promo codes, AI credit grants, teacher review credits, practice quota enforcement, entitlement checks.

### `app/modules/exams/`
- **`mock/`**: MockExam entity, ExamSession, MockRegistration, attempt lifecycle (CREATED → IN_PROGRESS → EXPIRED/FINALIZED), seat management, QR codes, OMR grading pipeline, paper PDF generation
- **`paper/`**: ExamVersion (answer keys), OMR submissions, PDF layout
- **`auth/`**: Separate authentication system for exam candidates (MK-ID or exam_access_id login, separate JWT issuer)

### `app/modules/tests/`
Per-skill content models and practice engine:
- **`reading/`**: Parts, passages, questions (MCQ/fill-in), auto-scoring
- **`listening/`**: Parts, audio segments, questions, options, auto-scoring
- **`writing/`**: Exams, tasks, formats (CEFR bands), AI grading pipeline, teacher evaluation
- **`speaking/`**: Parts 1.1/1.2/2/3, audio submissions, AI transcription + grading
- **`attempts/`**: Shared timer logic, answer persistence, submission handling
- **`scoring_policy.py`**: IELTS band → DTM scale mapping, CEFR classification

## Component Interactions

```
Request → Middleware Stack → Router → Depends(get_current_user) → Service → DB
                                                                 → External API
                                                                 → BackgroundTask
```

**Example: Student submits a Writing essay**
1. `POST /api/v1/writing/submit`
2. `get_current_user()` resolves session → User
3. `enforce_practice_limit()` checks tier/quota, writes `GlobalPracticeUsageLog`
4. `WritingService.submit()` creates `WritingResult` + `WritingAnswer` rows
5. `enforce_ai_quota()` deducts from subscription monthly limit or purchased credits
6. AI grading background task: `BackgroundTasks.add_task(ai_grader.grade_writing, ...)`
7. Task calls OpenAI API → scores → updates `WritingScore`, `WritingFeedback`
8. Response returns immediately (202 Accepted)

## Request Lifecycle

1. **TrustedHostMiddleware** — rejects requests with untrusted Host headers
2. **Static/Admin mount** — `/static/*` and `/admin/*` handled before API routers
3. **CORSMiddleware** — preflight handling, origin validation
4. **SessionMiddleware** — attaches encrypted session cookie (used by OIDC flows)
5. **request_id_middleware** — assigns UUID request ID, logs IN/OUT with timing
6. **admin_guard_middleware** — IP allowlist + FailureThrottle for `/admin` paths
7. **csrf_middleware** — Origin-based CSRF check for unsafe cookie-auth requests
8. **security_headers_middleware** — adds X-Content-Type-Options, X-Frame-Options, etc.
9. **Route handler** — executes endpoint function
10. **Exception handlers** — `AppError`, `RequestValidationError`, `StarletteHTTPException`, `IntegrityError`, `OperationalError`, `SQLAlchemyError`, global catch-all

## Authentication Flow Summary

```
Client → POST /api/v1/auth/phone/login
  → AuthService.authenticate_by_phone()
  → verify_password(hash) [argon2id]
  → create_access_token(user_id, {sid: session_id})
  → create_refresh_token()
  → UserSession saved to DB
  → Set httpOnly cookies: access_token + refresh_token
  → Response: {status: "success"}

Subsequent requests:
  → Cookie or Bearer header → decode_token() [HS256, iss/aud/type checks]
  → UserSession lookup in DB (checks is_revoked, expires_at)
  → User loaded → passed to handler
```

## Error Response Format

All errors follow a consistent envelope:
```json
{
  "error": {
    "status_code": 404,
    "code": "ADMIN_USER_DETAIL__404",
    "message": "Human-readable message in Uzbek",
    "fields": null,
    "request_id": "abc123..."
  }
}
```
Validation errors (422) populate `fields` with per-field error arrays.
