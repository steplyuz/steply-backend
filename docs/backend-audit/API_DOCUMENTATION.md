# API DOCUMENTATION

## Base URL
All endpoints are prefixed with `/api/v1`

## Authentication
- **Cookie-based**: `access_token` HttpOnly cookie (default)
- **Bearer token**: `Authorization: Bearer <token>` header (mobile / API clients)
- **Exam JWT**: separate token with issuer `examsauth.steply.uz` for exam candidate endpoints

## Role Hierarchy
`STUDENT` < `TEACHER` < `ADMIN` < `SUPER_ADMIN`

---

## Module: Auth (`/auth`)

### Phone Authentication
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/auth/phone/check` | — | Check if phone exists; returns registration hint |
| POST | `/auth/phone/login` | — | Send OTP for phone login |
| POST | `/auth/phone/register` | — | Register new user with phone |
| POST | `/auth/phone/otp/verify` | — | Verify OTP code, returns access + refresh tokens |

### Social Authentication
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/auth/telegram/redirect` | — | Start Telegram OIDC flow (Authorization Code + PKCE) |
| GET | `/auth/telegram/callback` | — | Telegram OIDC callback |
| POST | `/auth/telegram/popup/init` | — | Init OIDC for popup flow, returns state |
| GET | `/auth/telegram/popup/poll` | — | Poll for popup completion result |
| POST | `/auth/google/sign-in` | — | Google Sign-In (credential token) |

### Session Management
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/auth/logout` | Required | Revoke current session |
| GET | `/auth/me` | Required | Get current user profile |
| GET | `/auth/linked-accounts` | Required | List OAuth-linked accounts |

### Password Management
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/auth/password/change` | Required | Change password (old + new) |
| POST | `/auth/password/forgot` | — | Send reset OTP via phone |
| POST | `/auth/password/reset` | — | Reset password with OTP |
| POST | `/auth/password/set` | Required | Set password (force_password_change flow) |

### Token Refresh
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/auth/token/refresh` | Cookie/Bearer refresh | Rotate refresh token |

### Internal (Bot)
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/auth/internal/telegram/register/start` | Internal token | Initiate Telegram registration from bot |
| POST | `/auth/internal/telegram/register/contact` | Internal token | Save contact during bot registration |
| POST | `/auth/internal/telegram/register/code` | Internal token | Verify code during bot registration |

---

## Module: Billing (`/billing`)

### Plans & Products
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/billing/plans` | — | List active subscription plans |
| GET | `/billing/plans/{id}` | — | Get plan details |
| GET | `/billing/products` | — | List purchasable products (AI credits, mock exams) |
| GET | `/billing/products/{id}` | — | Get product details |

### Orders
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/billing/orders` | Required | Create new order |
| GET | `/billing/orders` | Required | List user's orders |
| GET | `/billing/orders/{id}` | Required | Get order details |
| POST | `/billing/orders/{id}/receipt` | Required | Upload payment receipt (magic byte validation) |
| POST | `/billing/orders/{id}/payment-details` | Required | Save payment reference details |

### Promo Codes
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/billing/promo-codes/validate` | Required | Validate promo code, returns discount |

### inPAY Webhook
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/billing/webhooks/inpay` | HMAC-SHA256 signature | Payment status webhook |

### Subscriptions
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/billing/subscription` | Required | Get active subscription + limits |
| GET | `/billing/subscription/history` | Required | Subscription history |

### Admin
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/billing/admin/orders` | ADMIN | List all orders with filters |
| PATCH | `/billing/admin/orders/{id}` | ADMIN | Update order status (approve/reject) |
| GET | `/billing/admin/reports/financial` | SUPER_ADMIN | Financial summary report |

---

## Module: Tests — Writing (`/tests/writing`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/tests/writing/exams` | Required | List writing exams |
| GET | `/tests/writing/exams/{id}` | Required | Get exam with tasks |
| POST | `/tests/writing/practice` | Required | Start writing practice attempt |
| GET | `/tests/writing/practice/{id}` | Required | Get practice attempt state |
| POST | `/tests/writing/practice/{id}/submit` | Required | Submit writing answer |
| POST | `/tests/writing/practice/{id}/finish` | Required | Finish attempt |
| GET | `/tests/writing/practice/{id}/result` | Required | Get graded result |
| POST | `/tests/writing/ai/grade` | Required | Trigger AI grading (uses AI quota) |

---

## Module: Tests — Reading (`/tests/reading`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/tests/reading/tests` | Required | List reading tests |
| GET | `/tests/reading/tests/{id}` | Required | Get test with passages/questions |
| POST | `/tests/reading/practice` | Required | Start practice attempt |
| GET | `/tests/reading/practice/{id}` | Required | Get attempt state |
| POST | `/tests/reading/practice/{id}/answer` | Required | Submit answer |
| POST | `/tests/reading/practice/{id}/finish` | Required | Finish attempt |
| GET | `/tests/reading/practice/{id}/result` | Required | Get result |

---

## Module: Tests — Listening (`/tests/listening`)

Same structure as Reading. Additionally:

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/tests/listening/audio/{id}` | Required | Stream audio file (private path) |

---

## Module: Tests — Speaking (`/tests/speaking`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/tests/speaking/tests` | Required | List speaking tests |
| GET | `/tests/speaking/tests/{id}` | Required | Get test structure |
| POST | `/tests/speaking/practice` | Required | Start practice attempt |
| GET | `/tests/speaking/practice/{id}` | Required | Get attempt state |
| POST | `/tests/speaking/practice/{id}/submit` | Required | Upload audio submission |
| POST | `/tests/speaking/practice/{id}/finish` | Required | Finish attempt |
| GET | `/tests/speaking/practice/{id}/result` | Required | Get result |
| POST | `/tests/speaking/ai/start` | Required | Start AI grading job (uses AI quota) |
| GET | `/tests/speaking/ai/jobs/{id}` | Required | Poll AI job status |

---

## Module: Mock Exams (`/exams/mock`)

### Public
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/exams/mock/exams` | — | List available mock exams |
| GET | `/exams/mock/exams/{id}` | — | Get exam details |

### Candidates
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/exams/mock/{id}/register` | Required | Register for a mock exam session |
| GET | `/exams/mock/registrations` | Required | List user's registrations |
| GET | `/exams/mock/registrations/{id}` | Required | Get registration details + QR |
| POST | `/exams/mock/attempts` | Required | Start a mock exam attempt |
| GET | `/exams/mock/attempts/{id}` | Required | Get attempt state |
| POST | `/exams/mock/attempts/{id}/autosave/{skill}` | Required | Autosave in-progress skill |
| POST | `/exams/mock/attempts/{id}/submit/{skill}` | Required | Submit skill |
| POST | `/exams/mock/attempts/{id}/finish` | Required | Finish entire attempt |
| GET | `/exams/mock/attempts/{id}/result` | Required | Get mock exam result |

### Admin
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/exams/mock/admin/attempts` | ADMIN | List all attempts |
| POST | `/exams/mock/admin/attempts/{id}/grade/{skill}` | ADMIN | Manually grade a skill |
| POST | `/exams/mock/admin/attempts/{id}/expire` | ADMIN | Expire an attempt |
| GET | `/exams/mock/admin/sessions` | ADMIN | List exam sessions |
| POST | `/exams/mock/admin/sessions` | SUPER_ADMIN | Create exam session |
| PATCH | `/exams/mock/admin/sessions/{id}` | SUPER_ADMIN | Update exam session |

---

## Module: Exams Auth (`/exams/auth`)

Separate JWT system for exam candidates:

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/exams/auth/login` | — | Login via student_id + exam_access_id |
| POST | `/exams/auth/login/mk-id` | — | Login via MK-ID (if enabled) |
| POST | `/exams/auth/token/refresh` | Exam cookie | Rotate exam refresh token |
| POST | `/exams/auth/logout` | Exam cookie | Revoke exam session |
| GET | `/exams/auth/me` | Exam cookie | Get candidate profile |

---

## Module: Exams Apply (`/exams/apply`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/exams/apply/{slug}` | — | Get registration form |
| POST | `/exams/apply/{slug}` | Turnstile CAPTCHA | Submit registration application |
| GET | `/exams/apply/{slug}/status` | — | Check application status |

---

## Module: Paper Exams (`/exams/paper`)

OMR-based paper exam workflows:

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/exams/paper/exams` | ADMIN | List paper exams |
| POST | `/exams/paper/admin/omr/process` | ADMIN | Process OMR scan upload |
| GET | `/exams/paper/admin/submissions` | ADMIN | List OMR submissions |
| PATCH | `/exams/paper/admin/submissions/{id}` | ADMIN | Update submission score |

---

## Module: Vocabulary (`/vocabulary`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/vocabulary/words` | Required | List vocabulary items |
| POST | `/vocabulary/words` | ADMIN | Create vocabulary item |
| GET | `/vocabulary/sets` | Required | List vocabulary sets |
| POST | `/vocabulary/practice` | Required | Start vocabulary practice |

---

## Module: User Management (`/users`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/users/me` | Required | Get own profile |
| PATCH | `/users/me` | Required | Update own profile |
| POST | `/users/me/avatar` | Required | Upload avatar |
| GET | `/users/me/activity` | Required | Activity summary |
| GET | `/users/admin` | ADMIN | List all users |
| GET | `/users/admin/{id}` | ADMIN | Get user details |
| PATCH | `/users/admin/{id}` | SUPER_ADMIN | Update user role/status |

---

## Module: Notifications (`/notifications`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/notifications` | Required | List user notifications |
| PATCH | `/notifications/{id}/read` | Required | Mark notification read |
| GET | `/notifications/admin/templates` | ADMIN | List notification templates |
| POST | `/notifications/admin/broadcast` | SUPER_ADMIN | Send broadcast notification |

---

## Module: Settings (`/settings`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/settings/app` | — | Get public app configuration |
| GET | `/settings/admin` | SUPER_ADMIN | Get all settings |
| PATCH | `/settings/admin` | SUPER_ADMIN | Update settings |

---

## Module: Bot (`/bot`)

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/bot/webhook` | Telegram signature | Telegram bot webhook |

---

## Module: Admin Panel (`/admin`)

fastadmin-powered admin panel at `/admin`. Registered models for each module. Protected by `AdminGuard` middleware checking:
1. User authenticated
2. Role ≥ ADMIN
3. IP in allowlist (when ADMIN_ALLOWED_IPS configured)

---

## Module: Health (`/health`)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/health` | — | Liveness check (DB ping) |
| GET | `/health/ready` | — | Readiness check (all deps) |

---

## Common Response Formats

### Success
```json
{
  "data": { ... },
  "message": "optional success message"
}
```

### Error
```json
{
  "error": {
    "code": "STABLE_SNAKE_CASE_CODE",
    "message": "Human readable message",
    "details": { ... }
  }
}
```

### Validation Error (422)
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "details": [
      { "field": "email", "message": "Invalid email format" }
    ]
  }
}
```

---

## Rate Limiting

Applied via `slowapi` decorators. Common limits:

| Endpoint group | Limit |
|---|---|
| OTP send (`/auth/phone/login`) | 3/minute per IP |
| OTP verify | 5 attempts, then lock |
| General auth endpoints | 10/minute per IP |
| AI grading trigger | Per-user quota enforced at service layer |
| Public endpoints | 60/minute per IP |

---

## CSRF Protection

All state-changing endpoints require either:
- `Origin` header matching `ALLOWED_ORIGINS`
- Or `Sec-Fetch-Site: same-origin`
- Or `Authorization: Bearer ...` header (exempt — mobile clients)

---

## File Upload Endpoints

| Endpoint | Max size | Validation |
|---|---|---|
| Receipt upload | ~10MB | Magic bytes: JPEG/PNG/PDF |
| Avatar upload | ~5MB | Magic bytes: JPEG/PNG |
| Speaking audio | ~20MB | MIME type audio/* |
| OMR scan | ~20MB | Magic bytes: JPEG/PNG/PDF |
