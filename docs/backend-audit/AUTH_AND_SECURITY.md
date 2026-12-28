# AUTHENTICATION & SECURITY DOCUMENTATION

## Two Separate JWT Systems

### System 1: Main User Auth (`app/modules/auth/`)
- **Issuer**: `auth.steply.uz`
- **Audience**: `["api.steply.uz", "app.steply.uz", "steply.uz"]`
- **Algorithm**: HS256 with `SECRET_KEY`
- **Access token TTL**: 15 minutes (cookie expiry 1 hour to allow silent refresh)
- **Refresh token TTL**: 30 days
- **Storage**: access via HttpOnly cookie `access_token`; refresh via HttpOnly cookie `refresh_token`

### System 2: Exam Candidate Auth (`app/modules/exams/auth/`)
- **Issuer**: `examsauth.steply.uz`
- **Audience**: `["cefr.steply.uz"]`
- **Algorithm**: HS256 with same `SECRET_KEY`
- **Used for**: CEFR exam delivery portal
- **Access**: separate exam cookies

---

## JWT Token Structure

### Access Token Claims
```json
{
  "iss": "auth.steply.uz",
  "sub": "<user_uuid>",
  "aud": ["api.steply.uz"],
  "iat": 1234567890,
  "nbf": 1234567890,
  "exp": 1234568790,
  "jti": "<unique_token_id>",
  "type": "access",
  "sid": "<session_uuid>"
}
```

### Refresh Token Claims
```json
{
  "iss": "auth.steply.uz",
  "sub": "<user_uuid>",
  "aud": ["api.steply.uz"],
  "iat": 1234567890,
  "nbf": 1234567890,
  "exp": 1264567890,
  "jti": "<unique_token_id>",
  "type": "refresh",
  "sid": "<session_uuid>",
  "fid": "<session_family_uuid>"
}
```

**Protected claims**: `iss`, `sub`, `aud`, `iat`, `nbf`, `jti`, `type`, `exp` — cannot be overridden by callers.

---

## Authentication Flow

### Phone OTP Login
1. `POST /auth/phone/login` — sends OTP via SMS or Telegram
2. OTP: 6 digits, HMAC-SHA256 keyed hash stored in DB, Fernet-encrypted copy for Telegram delivery
3. Rate limit: 3 sends per 60min per (phone, IP)
4. 5 failed verify attempts → code invalidated
5. `POST /auth/phone/otp/verify` — verifies OTP, creates UserSession, returns tokens

### Telegram OIDC (Authorization Code + PKCE)
1. `GET /auth/telegram/redirect` — generates `state`, `nonce`, PKCE verifier, stores Fernet-encrypted in DB
2. User authenticates at Telegram
3. `GET /auth/telegram/callback` — validates `state_hash` (atomic one-time claim via UPDATE WHERE used_at IS NULL), verifies `nonce`, verifies PKCE code_challenge, validates Telegram JWT (`alg:none` rejected), creates/links Identity

### Google Sign-In
1. Frontend receives Google credential token (popup)
2. `POST /auth/google/sign-in` — verifies RS256 signature via Google JWKS, checks `email_verified`, creates/links Identity
3. Uses `telegram_oidc_transactions` table for state (reused — table misnamed)

### Refresh Token Rotation
- `POST /auth/token/refresh`
- Atomic `claim_refresh_token()` via conditional UPDATE: `WHERE id=? AND is_revoked=false AND expires_at>now`
- **30-second grace window**: previous token accepted once after rotation (clock skew tolerance)
- **Stolen token detection**: on reuse after grace window, `on_reused_token()` revokes entire session family
- New session row created on each rotation with `rotated_from_id` chain

---

## Password Security

- **Algorithm**: Argon2id
- **Parameters**: time_cost=2, memory_cost=102400 (100 MiB), parallelism=4
- **Pepper**: optional `PASSWORD_PEPPER` env var XOR'd before hashing
- **Reset flow**: HMAC-SHA256 keyed OTP via phone; must verify before setting new password

---

## Session Management

### UserSession Table
- One row per active session
- Contains: `refresh_token_hash`, `session_family_id`, `rotated_from_id`, `user_agent`, `ip_address`, `expires_at`, `is_revoked`
- Every authenticated request looks up session by `sid` claim from JWT → validates not revoked, not expired

### Force Password Change
- `force_password_change=True` on User blocks all endpoints except `/auth/password/set`
- Used when admin creates accounts or when password reset requires forced change

---

## CSRF Protection (`app/core/csrf.py`)

```
Middleware: CsrfMiddleware

Safe methods (GET, HEAD, OPTIONS, TRACE): pass through
Authorization header present: pass through (mobile/API clients)

For all other methods:
  origin = request.headers.get("origin")
  sec_fetch_site = request.headers.get("sec-fetch-site")

  if sec_fetch_site == "same-origin": PASS
  if origin in ALLOWED_ORIGINS: PASS
  else: 403 FORBIDDEN
```

**Note**: Does not use Double-Submit Cookie or synchronizer token — relies on browser CORS + Origin header enforcement.

---

## Rate Limiting (`app/core/rate_limit.py`)

- Library: `slowapi` (Flask-Limiter port for Starlette)
- Storage: `memory://` (default) or `redis://` (via `RATE_LIMIT_STORAGE_URL`)
- IP detection: `_get_ip()` reads `X-Forwarded-For` only when `TRUST_PROXY_HEADERS=True`
- Key function per endpoint: typically IP-based

### FailureThrottle (`app/core/throttle.py`)
- Block on N consecutive failures for a time window
- Uses same storage backend as rate limiter
- Used for: OTP verify attempts, login attempts

---

## Admin Guard (`app/core/middleware/admin_guard.py`)

Middleware protecting `/admin` path:
1. Rejects unauthenticated requests → 302 redirect to login
2. Checks `global_role >= ADMIN`
3. Checks `ADMIN_ALLOWED_IPS` config (when set, blocks other IPs)
4. `ADMIN_ENABLED=False` → 404 for entire admin path

---

## Internal Token Auth (`app/core/internal_auth.py`)

Used for bot→API communication:
- `INTERNAL_API_TOKEN` env var
- Comparison via `hmac.compare_digest()` (timing-safe)
- Rejects empty tokens explicitly
- No IP restriction (relies on network-level separation)

---

## File Access Control (`app/core/file_storage.py`)

- `private_path(relative)`: resolves path under `PRIVATE_STORAGE_PATH`
- `ensure_private_file(path)`: **path containment check** — raises 403 if resolved path escapes storage root (directory traversal prevention)
- `safe_suffix(filename)`: strips all but the last extension
- `generated_name()`: random 32-hex filename (prevents enumeration)

---

## Webhook Verification

### inPAY Webhook
```python
expected = hmac.new(
    INPAY_SECRET_KEY.encode(),
    payload_bytes,
    hashlib.sha256
).hexdigest()

hmac.compare_digest(expected, signature_header)
```
- 300-second timestamp tolerance check
- Idempotency: order status checked before processing

---

## Security Findings

### HIGH Severity

**H1 — Password change endpoints lack rate limiting**
- File: `app/modules/auth/router.py:226` (`/auth/password/change`)
- File: `app/modules/auth/router.py:262` (`/auth/password/set`)
- Both endpoints have no `@limiter.limit()` decorator
- Risk: Brute-force old password via change endpoint; unlimited attempts at set endpoint

**H2 — Exam login endpoints lack IP-level rate limiting**
- Exam login only has FailureThrottle (per student_id), no IP-level limiter
- Risk: Distributed brute-force from many IPs each below threshold

### MEDIUM Severity

**M1 — Refresh token hash uses plain SHA-256 (not keyed HMAC)**
- `app/core/refresh_rotation.py`: stores `hashlib.sha256(token).hexdigest()`
- Risk: If DB is exfiltrated, tokens could be preimage-attacked (SHA-256 is fast)
- Fix: Use `hmac.new(SECRET_KEY, token, sha256).hexdigest()`

**M2 — OTP encrypted copy enables offline decryption**
- `verification_codes.code_encrypted` stores Fernet-encrypted OTP for Telegram delivery
- If `SECRET_KEY` is compromised, all pending OTPs are readable from DB dump

**M3 — `select_for_update()` is a no-op on SQLite**
- Used in `app/modules/billing/entitlements.py` for AI quota enforcement
- SQLite ignores `SELECT ... FOR UPDATE`; uses WAL-mode concurrent writes
- Risk: Double-spend on AI credits under high concurrency
- Mitigation: WAL + busy_timeout reduces window; would need explicit locking for true safety

**M4 — Google OIDC reuses `telegram_oidc_transactions` table**
- State for Google sign-in stored in telegram-named table
- Low risk but indicates code smell; dedicated table would be cleaner

**M5 — Admin IP allowlist not checked in production validator**
- `app/core/config.py` production validator doesn't enforce `ADMIN_ALLOWED_IPS` as required
- Deployment to production without IP restriction is not caught at startup

### LOW Severity

**L1 — Default `SECRET_KEY` in non-production environments**
- Config has `default="change-this-in-production"` for `SECRET_KEY`
- Production validator requires length ≥ 32 and rejects default value
- Risk only in dev/staging if misconfigured

**L2 — SessionMiddleware conditionally loaded**
- `app/main.py`: `SessionMiddleware` only added when `GOOGLE_CLIENT_ID` configured
- If Google auth added later, session state is inconsistent across deploys

**L3 — Internal endpoints accept from any IP**
- `app/modules/auth/router.py` internal bot endpoints only check token, not IP
- If `INTERNAL_API_TOKEN` leaks, any IP can call internal endpoints

### INFORMATIONAL

**I1 — Webhook error leaks error type**
- `app/modules/billing/router.py:432`: exception type included in webhook error response
- Recommendation: log exception, return generic error message

**I2 — No SQL injection risk (confirmed)**
- All DB queries via SQLAlchemy ORM with parameterized statements
- Raw SQL in Alembic migrations only (DDL, not user input)

**I3 — No XSS risk (confirmed)**
- API-only backend; no HTML rendering; no template injection surface

**I4 — No sensitive data in logs (confirmed)**
- Passwords, tokens not logged
- OTP codes not in log statements

---

## Security Headers (`app/core/middleware/security_headers.py`)

Applied to all responses:
```
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
X-XSS-Protection: 1; mode=block
Referrer-Policy: strict-origin-when-cross-origin
Content-Security-Policy: default-src 'none'
```

---

## Cookie Security

| Cookie | Flags |
|---|---|
| `access_token` | HttpOnly, SameSite=Lax, Secure (production) |
| `refresh_token` | HttpOnly, SameSite=Lax, Secure (production) |
| `exam_access_token` | HttpOnly, SameSite=Lax, Secure (production) |
| `exam_refresh_token` | HttpOnly, SameSite=Lax, Secure (production) |

`COOKIE_SECURE=True` enforced by production validator.

---

## Key Derivation (`app/core/keys.py`)

Domain-separated HMAC-SHA256 keys:
```python
def derive_key(purpose: str) -> bytes:
    return hmac.new(
        SECRET_KEY.encode(),
        f"steply:v1:{purpose}".encode(),
        hashlib.sha256
    ).digest()
```

Used for:
- `otp_hash` → OTP code hashing
- `fernet_otp` → OTP Fernet encryption
- `oidc_state` → OIDC state encryption
- `internal_token` → internal API token

Ensures compromise of one key derivation purpose doesn't affect others.
