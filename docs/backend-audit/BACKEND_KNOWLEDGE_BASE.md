# BACKEND KNOWLEDGE BASE

Complete reference for onboarding engineers to the Steply backend.

---

## Quick Reference

| Item | Value |
|---|---|
| Framework | FastAPI 0.128.0 / Starlette 0.50.0 |
| Python | 3.11+ |
| Database | SQLite (WAL mode) via aiosqlite |
| ORM | SQLAlchemy 2.0 async |
| Migrations | Alembic (38 migrations) |
| Auth | PyJWT HS256, Argon2id passwords |
| Deployment | Single server, single process |
| Test framework | pytest + pytest-asyncio |

---

## Directory Layout

```
app/
├── main.py                    # FastAPI app + lifespan + middleware + routers
├── core/
│   ├── config.py              # Settings (Pydantic v2 BaseSettings)
│   ├── database.py            # Engine, session factory, init_db()
│   ├── security.py            # Argon2id hasher, JWT create/decode
│   ├── keys.py                # HMAC-SHA256 key derivation
│   ├── csrf.py                # Origin-based CSRF middleware
│   ├── rate_limit.py          # slowapi Limiter + IP resolver
│   ├── throttle.py            # FailureThrottle class
│   ├── refresh_rotation.py    # Refresh token atomic rotation
│   ├── internal_auth.py       # Internal API token verification
│   ├── file_storage.py        # Private file path + traversal check
│   ├── errors.py              # AppError + make_code()
│   └── mixins.py              # TimestampMixin (canonical)
└── modules/
    ├── auth/                  # Users, sessions, OTP, social login
    ├── billing/               # Subscriptions, orders, payments, entitlements
    ├── users/                 # User profile management
    ├── tests/
    │   ├── writing/           # Writing test content + AI grading
    │   ├── reading/           # Reading test content
    │   ├── listening/         # Listening test content
    │   └── speaking/          # Speaking test content + AI pipeline
    ├── exams/
    │   ├── mock/              # Mock exam lifecycle + services
    │   ├── auth/              # Separate JWT system for exam portal
    │   ├── apply/             # Exam registration (CAPTCHA-protected)
    │   └── paper/             # OMR paper exam processing
    ├── notifications/         # SMS/email/Telegram notification queue
    ├── vocabulary/            # Vocabulary items + practice
    ├── settings/              # App configuration (admin-manageable)
    ├── referrals/             # Referral credit system (partial)
    └── bot/                   # Telegram bot webhook handler
```

---

## How a Request Is Processed

```
1. HTTP request arrives
2. Middleware stack (in order):
   TrustedHostMiddleware → reject non-whitelisted hosts
   CORSMiddleware → preflight + CORS headers
   SessionMiddleware → parse session cookie (Google OAuth state)
   RequestIdMiddleware → attach X-Request-ID
   AdminGuardMiddleware → protect /admin path
   CsrfMiddleware → check Origin header for mutations
   SecurityHeadersMiddleware → add security headers to response

3. Router matches path → endpoint function called

4. FastAPI dependency injection:
   get_db() → opens AsyncSession, yields, commits/rollbacks after
   get_current_user() → reads JWT from cookie/header
                      → decodes + validates claims
                      → queries UserSession in DB
                      → returns User object
   require_role(ADMIN) → checks user.global_role

5. Business logic runs

6. Response returned

7. Exception handlers (in app/main.py):
   AppError → 4xx with structured JSON error
   RequestValidationError → 422 with field details
   HTTPException → standard FastAPI handler
   IntegrityError → 409 Conflict
   OperationalError → 503 Service Unavailable (DB busy)
   SQLAlchemyError → 500
   Exception → 500 (generic)
```

---

## Authentication Quick Reference

### Get the current user in an endpoint:
```python
from app.modules.auth.dependencies import get_current_user

@router.get("/me")
async def get_me(user: User = Depends(get_current_user)):
    return user
```

### Require a minimum role:
```python
from app.modules.auth.dependencies import require_role
from app.modules.auth.models import UserRole

@router.delete("/admin/users/{id}")
async def delete_user(
    id: UUID,
    _: User = Depends(require_role(UserRole.SUPER_ADMIN))
):
    ...
```

### Create an access token:
```python
from app.core.security import create_access_token

token = create_access_token(
    subject=str(user.id),
    session_id=str(session.id),
    extra_claims={"type": "access"}
)
```

---

## Database Session Quick Reference

### In an endpoint:
```python
from app.core.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession

@router.post("/items")
async def create_item(db: AsyncSession = Depends(get_db)):
    item = Item(name="test")
    db.add(item)
    # commit happens automatically in get_db() after yield
    return item
```

### Manual transaction:
```python
async with AsyncSessionLocal() as db:
    async with db.begin():
        # explicit transaction
        result = await db.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
```

---

## Error Handling Quick Reference

### Raise a known error:
```python
from app.core.errors import AppError

raise AppError(
    status_code=400,
    code="INVALID_PROMO_CODE",
    message="Promo code has expired"
)
```

### Auto-generated code from class name:
```python
class InvalidPromoCode(AppError):
    # code = "INVALID_PROMO_CODE" (auto-generated)
    def __init__(self):
        super().__init__(status_code=400, message="Promo code has expired")
```

---

## Configuration Quick Reference

### Add a new config field:
```python
# app/core/config.py
class Settings(BaseSettings):
    MY_NEW_FEATURE_ENABLED: bool = False
    MY_API_KEY: str = ""
```

### Access settings anywhere:
```python
from app.core.config import settings

if settings.MY_NEW_FEATURE_ENABLED:
    ...
```

### Production validator:
```python
@model_validator(mode="after")
def validate_production(self):
    if self.ENVIRONMENT == "production":
        assert self.MY_API_KEY, "MY_API_KEY required in production"
    return self
```

---

## Subscription Entitlement Quick Reference

### Check if user can access a skill:
```python
from app.modules.billing.entitlements import plan_allows_skill, get_active_subscription

subscription = await get_active_subscription(db, user.id)
if not plan_allows_skill(subscription, SkillType.SPEAKING):
    raise AppError(status_code=403, code="SKILL_NOT_INCLUDED", message="Upgrade required")
```

### Enforce practice limits:
```python
from app.modules.billing.entitlements import enforce_practice_limit

await enforce_practice_limit(db, user.id, SkillType.READING, subscription.tier)
# Raises HTTP 429 if limit exceeded
```

### Enforce AI quota:
```python
from app.modules.billing.entitlements import enforce_ai_quota

usage = await enforce_ai_quota(db, user.id, feature="writing")
# Returns AIUsage record
# Raises HTTP 402 if no quota
```

---

## Adding a New Module

1. Create `app/modules/{name}/` directory
2. Add `models.py` (import `Base` from `app.core.database`)
3. Add `router.py` with `APIRouter(prefix="/{name}")`
4. Add `schemas.py` for Pydantic request/response models
5. Register router in `app/main.py`:
   ```python
   from app.modules.{name}.router import router as name_router
   app.include_router(name_router, prefix="/api/v1")
   ```
6. Create Alembic migration:
   ```bash
   alembic revision --autogenerate -m "add {name} tables"
   alembic upgrade head
   ```

---

## Subscription Tiers & Their Limits

| Setting | Table | Admin-configurable |
|---|---|---|
| Skill access | `TierSkillAccess` / `SubscriptionPlan.included_skills` | Yes |
| Practice limits | `TierPracticeLimit` | Yes |
| AI quota | `SubscriptionPlan.ai_limit` | Yes (per plan) |

Changes to these tables take effect immediately without deployment.

---

## Key Business Rules

1. **FREE users always get READ-ONLY access** to basic content; no AI features.
2. **AI quota is shared** across writing and speaking — one pool per user/month.
3. **Mock exam attempts expire server-side** — `expires_at` checked on every submit.
4. **Refresh token rotation revokes entire session family** if reused after grace period.
5. **IDOR protection**: all user-owned resource lookups return 404 (not 403) if not owned by requester.
6. **Telegram OTP codes** are Fernet-encrypted in DB for delivery; plain codes never stored.
7. **Audio files** served from private storage with path containment check.
8. **Admin IP allowlist** (`ADMIN_ALLOWED_IPS`) applies to entire `/admin` path.

---

## Environment Variables Reference

| Variable | Required | Purpose |
|---|---|---|
| `SECRET_KEY` | Yes | JWT signing + key derivation (≥32 chars) |
| `DATABASE_URL` | Yes | SQLite path (`sqlite+aiosqlite:///./db.sqlite3`) |
| `ENVIRONMENT` | Yes | `development` / `production` |
| `FRONTEND_URL` | Yes | Allowed CORS origin |
| `ALLOWED_ORIGINS` | Yes | Comma-separated list |
| `TRUSTED_HOSTS` | Yes | Comma-separated list |
| `COOKIE_SECURE` | Prod | Must be `true` in production |
| `OPENAI_API_KEY` | Optional | AI grading/transcription |
| `TELEGRAM_BOT_TOKEN` | Optional | Telegram bot |
| `TELEGRAM_OIDC_*` | Optional | Telegram social login |
| `GOOGLE_CLIENT_ID` | Optional | Google social login |
| `ESKIZ_*` | Optional | SMS OTP delivery |
| `RESEND_API_KEY` | Optional | Email delivery |
| `INPAY_*` | Optional | Online payments |
| `INTERNAL_API_TOKEN` | Optional | Bot→API calls |
| `ADMIN_ALLOWED_IPS` | Optional | Admin IP allowlist |
| `STT_PROVIDER` | Optional | `openai` / `aws` / `local` |
| `TURNSTILE_SECRET_KEY` | Optional | CAPTCHA for exam apply |
| `RATE_LIMIT_STORAGE_URL` | Optional | Redis URL for rate limiting |

---

## Glossary

| Term | Meaning |
|---|---|
| MockExam | Full IELTS simulation exam (all 4 skills) |
| PracticeAttempt | Single-skill practice session |
| ExamSession | Physical exam sitting at a center on a date |
| MockRegistration | Student enrollment in an ExamSession |
| student_id | Auto-generated MK-XXXXXX identifier for exam portal |
| exam_access_id | Secret used with student_id to login to exam portal |
| scope_key | Uniqueness key preventing double-attempt on same exam |
| session family | Group of refresh tokens linked by rotation chain |
| AICreditGrant | Purchased AI credits (non-expiring) |
| SubscriptionTier | FREE / PLUS / PRO access level |
| TierPracticeLimit | Admin-configurable attempt quotas per tier |
| FailureThrottle | Block account/IP after N consecutive failures |
| AppError | Base exception → structured JSON error response |
| derive_key(purpose) | HMAC-SHA256 domain-separated key derivation |
| OIDC | OpenID Connect (OAuth2 + identity) |
| PKCE | Proof Key for Code Exchange (OIDC security extension) |
| OMR | Optical Mark Recognition (paper exam scanning) |
| CEFR | Common European Framework of Reference for Languages |
