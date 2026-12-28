# TESTING & CODE QUALITY AUDIT

## Test Suite Overview

### Framework
- **pytest** with `pytest-asyncio`
- **httpx.AsyncClient** via `asgi_transport` for HTTP layer testing
- **SQLite in-memory** database for test isolation (inferred from setup)

### Test File Structure
```
tests/
├── conftest.py           # Global fixtures + test configuration
├── test_auth/
│   ├── test_phone_login.py
│   ├── test_otp.py
│   ├── test_telegram_oidc.py
│   └── test_google_signin.py
├── test_billing/
│   ├── test_orders.py
│   ├── test_subscription.py
│   └── test_webhooks.py
├── test_exams/
│   ├── test_mock_lifecycle.py
│   ├── test_entitlements.py
│   └── test_exam_auth.py
└── test_tests/
    ├── test_writing.py
    ├── test_reading.py
    └── test_speaking.py
```

(Note: exact test count not measured — `conftest.py` was read but individual test files were not fully explored)

---

## Test Configuration (`tests/conftest.py`)

```python
# Minimal configuration
import os
os.environ["TRUSTED_HOSTS"] = "testclient"

@pytest.fixture(autouse=True)
def exam_login_enabled(monkeypatch):
    monkeypatch.setenv("EXAMS_MK_ID_LOGIN_ENABLED", "True")
    # Clear login time window for predictable testing
    monkeypatch.setattr("app.modules.exams.auth.TIME_WINDOW", 0)
```

**Observations**:
- Very minimal global fixture — most setup deferred to individual test modules
- `autouse=True` for exam login setup means all tests run with MK-ID enabled
- No global database fixture in root conftest — each test module likely manages its own

---

## Test Coverage Assessment

### Well-Tested Areas (inferred from file presence)
- **Auth flows**: phone login, OTP, Telegram OIDC, Google Sign-In
- **Billing**: order creation, subscription, webhook handling
- **Mock exam lifecycle**: start → submit → finish
- **Entitlements**: subscription tier access control

### Likely Under-Tested Areas
- **Speaking AI pipeline**: background tasks are hard to test without mocking
- **External service integrations**: Eskiz, inPAY, AWS Transcribe
- **Admin endpoints**: financial reports, user management
- **Telegram Bot handlers**: aiogram event handling
- **OMR paper exam processing**: opencv + pytesseract
- **Error edge cases**: DB `OperationalError`, network timeouts, partial failures

### No Tests Found For
- `app/modules/vocabulary/`
- `app/modules/notifications/` delivery worker
- `app/core/keys.py`, `app/core/refresh_rotation.py` (unit tests)
- `app/core/file_storage.py` path traversal prevention

---

## Code Quality Findings

### Duplicate Code
1. **Three `TimestampMixin` definitions**:
   - `app/core/mixins.py` (canonical)
   - `app/modules/auth/models.py` (duplicate)
   - `app/modules/exams/auth/models.py` (duplicate)
   
   Risk: divergent implementations; fix: import from `app/core/mixins.py`

2. **Multiple FailureThrottle instantiations**: each module creates its own instance with different keys — acceptable but could be centralized

### Inconsistent Patterns
1. **ORM style**: `app/modules/exams/paper/models.py` uses old `Column(...)` syntax; all other modules use `Mapped[T] = mapped_column(...)` (SQLAlchemy 2.0 style)
2. **Response wrapper**: some endpoints return raw Pydantic models, others wrap in `{"data": ...}` — inconsistent API contract
3. **Error codes**: `make_code()` auto-generates from class name but some places use manual string codes

### Type Hints
- Core modules: consistently typed with Pydantic v2 models and SQLAlchemy `Mapped[T]`
- Some service functions missing return type annotations
- No `mypy` configuration found — type checking not enforced in CI

### Linting
- No `.flake8`, `.pylintrc`, or `ruff.toml` found
- No pre-commit hooks detected
- **Recommendation**: add `ruff` for fast linting + formatting

---

## Test Infrastructure Quality

### Database Isolation
- Tests likely use separate SQLite in-memory DB per test session
- `init_db()` creates fresh schema; Alembic migrations applied in test setup
- No rollback-per-test pattern detected (full DB per module)

### External Service Mocking
- Tests for inPAY webhook: webhook signature must be mocked or real
- Tests for OTP: Eskiz client likely mocked; real SMS not sent in tests
- Tests for AI grading: OpenAI client likely mocked — otherwise tests consume real API quota

### Async Test Configuration
```python
# Typical pattern in async test modules
import pytest
pytestmark = pytest.mark.asyncio
```
- All test functions likely async with `pytest-asyncio`

---

## Missing Test Infrastructure

| Missing | Impact |
|---|---|
| Test coverage measurement (`pytest-cov`) | Don't know actual % coverage |
| Property-based testing (Hypothesis) | Input validation edge cases untested |
| Load testing (Locust/k6) | Unknown performance under concurrent users |
| Contract tests for external APIs | Breaking API changes not caught |
| Mutation testing | Test quality unknown |
| Integration tests with real SQLite | Currently unit-testing against mocks? |

---

## CI/CD Status

No CI configuration files found (no `.github/workflows/`, no `Dockerfile`, no `docker-compose.yml`).

**Risk**: No automated test runs on pull requests; manual testing only.

---

## Recommendations

### Immediate
1. Add `pytest-cov` and measure coverage baseline; target ≥80% for core modules
2. Add `ruff` linter with pre-commit hook
3. Add `mypy` for static type checking (at least for `app/core/`)
4. Write unit tests for security-critical functions: `claim_refresh_token()`, `enforce_ai_quota()`, `ensure_private_file()`

### Short-term
5. Add CI pipeline (GitHub Actions): lint → type-check → test → coverage report
6. Mock external services consistently: create `tests/mocks/` with fixtures for OpenAI, Eskiz, inPAY
7. Add integration test for the full Speaking AI job flow (mocked STT + grading)
8. Remove duplicate `TimestampMixin` definitions

### Long-term
9. Add load tests for entitlement check endpoint (expected high QPS)
10. Add Hypothesis tests for promo code validation, score calculation
