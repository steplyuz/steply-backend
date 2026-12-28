# TECHNICAL DEBT REGISTER

## Severity Levels
- **CRITICAL**: Active security risk or data integrity issue
- **HIGH**: Causes or risks production bugs under realistic conditions
- **MEDIUM**: Degrades maintainability or hides future bugs
- **LOW**: Code quality issues, cleanup

---

## CRITICAL

### TD-C1: `SELECT...FOR UPDATE` no-op on SQLite
**File**: `app/modules/billing/entitlements.py`
**Issue**: `select_for_update()` is called to prevent double-spend on AI credits but SQLite ignores it. Under concurrent requests (two API calls within the same millisecond), both reads may see sufficient credits before either write completes.
**Risk**: Users may consume more AI credits than purchased.
**Fix**: Migrate to PostgreSQL, or implement application-level mutex (e.g., `asyncio.Lock` per user keyed by user_id).

---

## HIGH

### TD-H1: Password change endpoints lack rate limiting
**File**: `app/modules/auth/router.py:226, :262`
**Issue**: `/auth/password/change` and `/auth/password/set` have no `@limiter.limit()` decorator.
**Risk**: Brute-force old password via change endpoint; unlimited attempts at set endpoint.
**Fix**: Add `@limiter.limit("5/minute")` to both endpoints.

### TD-H2: Refresh token stored as plain SHA-256
**File**: `app/core/refresh_rotation.py`
**Issue**: `hashlib.sha256(token).hexdigest()` — no keyed MAC.
**Risk**: DB compromise allows preimage attack (SHA-256 is fast to compute).
**Fix**: `hmac.new(derive_key("refresh_token_hash"), token_bytes, sha256).hexdigest()`.

### TD-H3: Speaking AI jobs lost on server crash
**File**: `app/modules/tests/speaking/ai_service.py`
**Issue**: Jobs stored in `SpeakingAIJob` but executed via `FastAPI BackgroundTasks` (in-process). Server crash leaves jobs with `status="running"` forever.
**Risk**: Users lose AI credits + get no result; no recovery path.
**Fix**: Use persistent queue (ARQ + Redis or Celery). Add a startup task that resets stuck jobs and refunds credits.

### TD-H4: Local faster-whisper serializes all transcriptions
**File**: `app/modules/tests/speaking/transcription.py`
**Issue**: `_whisper_lock = threading.Lock()` forces single-threaded transcription even when multiple jobs run concurrently.
**Risk**: Under concurrent AI jobs, transcriptions queue behind the lock — speaking grading latency grows linearly with concurrent jobs.
**Fix**: Model loading is slow but inference can be parallelized if loaded once into RAM. Consider per-job model instantiation or thread pool approach.

---

## MEDIUM

### TD-M1: Three copies of `TimestampMixin`
**Files**: `app/core/mixins.py`, `app/modules/auth/models.py`, `app/modules/exams/auth/models.py`
**Issue**: Three independent `TimestampMixin` class definitions. If one diverges, models silently use different timestamp behavior.
**Fix**: Remove from auth and exams/auth modules; import from `app.core.mixins`.

### TD-M2: `BillingOrder.id` uses `String(36)` instead of UUID
**File**: `app/modules/billing/models.py`
**Issue**: All other PK columns use `UUID` type (PostgreSQL native or SQLAlchemy UUID). BillingOrder uses `String(36)` (UUID as string).
**Fix**: Migrate to `UUID` type with Alembic migration.

### TD-M3: `MockSkillAttempt.submitted_at` missing timezone
**File**: `app/modules/exams/mock/models.py`
**Issue**: `submitted_at = Column(DateTime)` — all other datetime columns use `DateTime(timezone=True)`.
**Risk**: Timezone-naive datetimes cause comparison bugs with UTC datetimes.
**Fix**: `DateTime(timezone=True)` + migration.

### TD-M4: `practice_attempts.result_id` is a polymorphic soft reference
**File**: `app/modules/exams/mock/models.py`
**Issue**: Integer FK pointing to different tables depending on `skill` column. No DB-level referential integrity.
**Risk**: Orphaned result_ids after result deletion; `result_id` can silently point to wrong table.
**Fix**: Create per-skill result reference columns, or use proper polymorphic FK with SQLAlchemy.

### TD-M5: `billing_orders.product_id` is a soft string reference
**File**: `app/modules/billing/models.py`
**Issue**: `product_id` stores IDs from different tables depending on `product_type`. No FK constraint.
**Risk**: Orphaned orders if products are deleted; no cascade.
**Fix**: Consider per-type FK columns or a polymorphic FK approach.

### TD-M6: `PromoCode` missing check for at least one discount type
**File**: `app/modules/billing/models.py`
**Issue**: Both `discount_percent` and `discount_amount` are nullable. A promo code with both NULL passes model validation.
**Fix**: Add `CheckConstraint("discount_percent IS NOT NULL OR discount_amount IS NOT NULL")`.

### TD-M7: Google OIDC reuses `telegram_oidc_transactions` table
**File**: `app/modules/auth/router.py`
**Issue**: Google sign-in state stored in `telegram_oidc_transactions`. Table name misleads.
**Fix**: Rename to `oidc_transactions` or create `google_oidc_transactions`.

### TD-M8: `exams/paper/models.py` uses old SQLAlchemy Column syntax
**File**: `app/modules/exams/paper/models.py`
**Issue**: Uses legacy `Column(...)` instead of `Mapped[T] = mapped_column(...)`.
**Risk**: Type checker can't infer column types; inconsistent style.
**Fix**: Migrate to `Mapped[T]` syntax.

### TD-M9: AI job transcript not stored for review
**File**: `app/modules/tests/speaking/ai_service.py`
**Issue**: STT transcripts used for grading but not persisted. If grading fails, transcript is lost.
**Fix**: Save transcript in `SpeakingAIEvaluation` or dedicated column before grading.

---

## LOW

### TD-L1: Inconsistent API response wrapping
**Issue**: Some endpoints return `{"data": ...}` wrapper, others return plain objects.
**Fix**: Standardize on wrapper via global response schema or `JSONResponse` helper.

### TD-L2: No linter/formatter configuration
**Issue**: No `ruff.toml`, `.flake8`, or `pyproject.toml` with linter config.
**Fix**: Add `ruff` with standard config; enforce via pre-commit hook.

### TD-L3: No CI pipeline
**Issue**: No `.github/workflows/` or equivalent.
**Fix**: Add GitHub Actions: lint → type-check → test.

### TD-L4: `ExamSession.seats_taken` missing check constraint
**File**: `app/modules/exams/mock/models.py`
**Issue**: `seats_taken` can go negative if decremented on cancellation.
**Fix**: `CheckConstraint("seats_taken >= 0")`.

### TD-L5: No `mypy` configuration
**Issue**: Type annotations present throughout but not enforced.
**Fix**: Add `mypy` with `strict = False` baseline; tighten over time.

### TD-L6: `ReferralCredit` missing balance check constraint
**File**: `app/modules/referrals/models.py`
**Issue**: Unlike `AICreditGrant`, no CHECK for `amount_remaining >= 0`.
**Fix**: Add `CheckConstraint("amount_remaining >= 0 AND amount_remaining <= amount_total")`.

### TD-L7: Webhook 500 response leaks exception type
**File**: `app/modules/billing/router.py:432`
**Issue**: Exception class name included in webhook error response body.
**Fix**: Log exception, return generic `{"status": "error"}`.

---

## Debt Summary by Category

| Category | Count | Highest Severity |
|---|---|---|
| Security | 3 | HIGH |
| Data integrity | 2 | CRITICAL + HIGH |
| Reliability | 1 | HIGH |
| DB schema | 5 | MEDIUM |
| Code duplication | 2 | MEDIUM |
| Code quality | 5 | LOW |

**Total technical debt items**: 18
