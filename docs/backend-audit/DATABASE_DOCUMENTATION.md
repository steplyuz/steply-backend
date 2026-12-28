# DATABASE DOCUMENTATION

## Overview

- **Engine**: SQLite with WAL journal mode + FK enforcement + busy_timeout=15s
- **ORM**: SQLAlchemy 2.0 (async, declarative mapped_column style)
- **Migrations**: Alembic (38 versions; head = `0037_tier_ai_limits`)
- **Connection**: aiosqlite driver; `async_sessionmaker` with `expire_on_commit=False`

## Total Tables: ~55

---

## Module: Auth (`app/modules/auth/models.py`)

### `users`
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK |
| is_active | Boolean | NOT NULL default=True |
| force_password_change | Boolean | NOT NULL default=False |
| global_role | Enum(UserRole) | NOT NULL default=STUDENT |
| hashed_password | String(255) | nullable |
| last_login_at | DateTime(tz) | nullable |
| registration_method | String(24) | nullable, indexed |
| telegram_user_id | BigInteger | unique, indexed, nullable |
| created_at, updated_at | DateTime(tz) | NOT NULL |

**Relationships**: profile (1:1 cascade), contacts (1:N selectin cascade), sessions (1:N cascade), identities (1:N selectin cascade)

### `user_profiles`
| Column | Type | Constraints |
|---|---|---|
| user_id | UUID | PK + FK→users.id CASCADE |
| full_name | String(255) | nullable |
| username | String(50) | unique, nullable |
| avatar_url | String(500) | nullable |
| bio | Text | nullable |
| birth_date | Date | nullable |
| gender | Enum(Gender) | nullable |
| language | String(10) | nullable |
| timezone | String(50) | nullable |

### `user_contacts`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK autoincrement |
| user_id | UUID | FK→users.id CASCADE, indexed |
| contact_type | Enum(ContactType) | NOT NULL |
| value | String(255) | NOT NULL |
| is_verified | Boolean | NOT NULL |
| is_primary | Boolean | NOT NULL |

**Unique**: (contact_type, value)

### `identities`
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK |
| user_id | UUID | FK→users.id CASCADE, indexed |
| provider | String(32) | NOT NULL |
| provider_user_id | String(255) | NOT NULL |

**Unique**: (provider, provider_user_id)
**Index**: (user_id, provider)

### `telegram_oidc_transactions`
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK |
| state_hash | String(64) | unique, indexed |
| nonce_hash | String(64) | NOT NULL |
| nonce_encrypted | Text | NOT NULL |
| browser_secret_hash | String(64) | NOT NULL |
| code_verifier_encrypted | Text | NOT NULL |
| created_at | DateTime(tz) | NOT NULL |
| expires_at | DateTime(tz) | indexed |
| used_at | DateTime(tz) | nullable |

### `user_sessions`
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK |
| user_id | UUID | FK→users.id CASCADE, indexed |
| session_family_id | UUID | indexed |
| rotated_from_id | UUID | nullable |
| refresh_token_hash | String(128) | indexed |
| user_agent | String(255) | nullable |
| ip_address | String(50) | nullable |
| expires_at | DateTime(tz) | indexed |
| is_revoked | Boolean | NOT NULL |

### `verification_codes`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| target | String(255) | indexed |
| purpose | Enum(OtpPurpose) | NOT NULL |
| channel | Enum(OtpChannel) | NOT NULL |
| code_hash | String(128) | nullable |
| failed_attempts | Integer | NOT NULL default=0 |
| send_count | Integer | NOT NULL default=1 |
| last_sent_at | DateTime(tz) | NOT NULL |
| bot_token | String(64) | unique, indexed, nullable |
| telegram_chat_id | String(64) | nullable |
| telegram_user_id | BigInteger | indexed, nullable |
| code_encrypted | Text | nullable |
| payload | Text | nullable |
| expires_at | DateTime(tz) | indexed |
| is_used | Boolean | NOT NULL |

**Composite index**: (target, purpose, is_used)

### `otp_send_limits`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| target | String(255) | NOT NULL |
| purpose | String(32) | NOT NULL |
| ip_hash | String(64) | NOT NULL |
| send_count | Integer | NOT NULL |
| window_started_at | DateTime(tz) | NOT NULL |

**Unique**: (target, purpose, ip_hash)

---

## Module: Billing (`app/modules/billing/models.py`)

### `subscription_plans`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| name | String | unique |
| tier | Enum(SubscriptionTier) | FREE/PLUS/PRO |
| price | Integer | |
| duration_days | Integer | |
| ai_limit | Integer | default=0 |
| ai_enabled | Boolean | |
| included_skills | JSON | |
| is_active | Boolean | |

### `user_subscriptions`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| user_id | UUID | FK→users.id, indexed |
| plan_id | Integer | FK→subscription_plans.id |
| start_date | DateTime | |
| end_date | DateTime | indexed |
| is_active | Boolean | |

**Missing index**: (user_id, is_active, end_date) — common entitlement query pattern

### `billing_orders`
| Column | Type | Constraints |
|---|---|---|
| id | String(36) | PK (UUID as string — inconsistent) |
| user_id | UUID | FK→users.id, indexed |
| product_type | Enum(BillingProductType) | |
| product_id | String(100) | nullable (no FK — soft reference) |
| product_title | String | |
| amount | Integer | |
| original_amount | Integer | nullable |
| discount_amount | Integer | |
| status | Enum(BillingOrderStatus) | indexed |
| receipt_path | String | nullable |
| receipt_storage_key | String | indexed, nullable |
| payment_provider | String | nullable |
| provider_payment_id | String | unique+indexed, nullable |
| provider_checkout_url | Text | nullable |
| promo_code_id | Integer | FK→promo_codes.id, indexed, nullable |
| reviewed_by | UUID | FK→users.id SET NULL, nullable |
| reviewed_at | DateTime | nullable |

### `ai_credit_grants`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| user_id | UUID | FK→users.id, indexed |
| order_id | Integer | FK→billing_orders.id CASCADE, unique |
| credits_total | Integer | CHECK > 0 |
| credits_remaining | Integer | CHECK 0..total |

**Index**: (user_id, credits_remaining)

### `ai_usage`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| user_id | UUID | FK→users.id, indexed |
| answer_id | Integer | FK→writing_answers.id CASCADE, unique, nullable |
| job_id | Integer | unique, nullable — **NO FK** (soft ref to speaking_ai_jobs) |
| feature | String | CHECK IN ('writing', 'speaking') |
| billing_source | String | CHECK IN ('subscription', 'purchased') |
| purchased_units | Integer | default=0 |

**Index**: (user_id, billing_source, created_at)

### `promo_codes`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| code | String | unique, indexed |
| discount_percent | Integer | nullable |
| discount_amount | Integer | nullable |
| max_usage | Integer | nullable |
| used_count | Integer | |
| activates_plan_id | Integer | FK→subscription_plans.id, nullable |
| valid_from/until | DateTime | nullable |
| is_active | Boolean | |

**Missing**: CHECK constraint ensuring at least one of discount_percent/discount_amount is non-null

---

## Module: Mock Exams (`app/modules/exams/mock/models.py`)

### `mock_exams`
| Column | Type | Constraints |
|---|---|---|
| id | String(64) | PK (MK-DDMMYY-NNN format) |
| reading_id | String | FK→reading_tests.id |
| listening_id | String | FK→listening_tests.id, nullable |
| writing_id | String | FK→writing_exams.id, nullable |
| speaking_id | String | FK→speaking_tests.id NOT NULL |
| title, description | String/Text | |
| cefr_level | String | |
| duration_minutes | Integer | |
| price | Integer | |
| is_active | Boolean | |

### `exam_sessions`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK, indexed |
| mock_exam_id | String | FK→mock_exams.id CASCADE |
| exam_date | DateTime | |
| center_name, room_name, location_address | String | |
| region | String | nullable |
| delivery_mode | String(16) | |
| registration_slug | String | unique+indexed, nullable |
| capacity | Integer | nullable |
| seats_taken | Integer | default=0 (no CHECK constraint) |
| required_documents | JSON | |
| requires_online_payment | Boolean | |
| is_active | Boolean | |

### `mock_registrations`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK, indexed |
| user_id | UUID | FK→users.id CASCADE |
| session_id | Integer | FK→exam_sessions.id CASCADE |
| mock_exam_id | String | FK→mock_exams.id CASCADE |
| billing_order_id | Integer | FK→billing_orders.id SET NULL, nullable |
| full_name | String | |
| student_id | String | unique, indexed (MK ID) |
| exam_access_id | String | unique, indexed |
| qr_token | String | unique, indexed |
| status | Enum(RegistrationStatus) | |

**Unique**: (user_id, session_id)

### `mock_exam_attempts`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK, indexed |
| user_id | UUID | FK→users.id CASCADE |
| mock_exam_id | String | FK→mock_exams.id CASCADE |
| registration_id | Integer | FK→mock_registrations.id SET NULL, unique+nullable |
| session_id | Integer | FK→exam_sessions.id SET NULL, indexed, nullable |
| status | Enum(AttemptStatus) | |
| started_at | DateTime | |
| allowed_duration_seconds | Integer | nullable |
| expires_at | DateTime(tz) | indexed, nullable |
| active_scope_key | String | unique+indexed, nullable |
| finished_at | DateTime | nullable |
| is_finished | Boolean | |

**Indexes**: (user_id, mock_exam_id, is_finished), (session_id, started_at)

### `mock_skill_attempts`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK |
| user_id | UUID | FK→users.id CASCADE |
| attempt_id | Integer | FK→mock_exam_attempts.id CASCADE |
| skill | Enum(SkillType) | |
| speaking_test_id | String | FK→speaking_tests.id, nullable |
| raw_score, scaled_score | Float | |
| cefr_level | String | nullable |
| is_checked | Boolean | |
| submitted_at | DateTime | nullable (no timezone!) |

**Unique**: (attempt_id, skill)

### `practice_attempts`
| Column | Type | Constraints |
|---|---|---|
| id | Integer | PK, indexed |
| user_id | UUID | FK→users.id CASCADE, indexed |
| skill | Enum(SkillType) | |
| test_id | String | |
| mode | String | |
| part_number | Integer | nullable |
| status | String | |
| expires_at | DateTime(tz) | indexed, nullable |
| active_scope_key | String | unique+indexed, nullable |
| result_id | Integer | nullable — **NO FK** (polymorphic soft ref) |

---

## Module: Exams Auth (`app/modules/exams/auth/models.py`)

### `exams_auth_sessions`
Similar to `user_sessions` but separate for exam candidates with its own JWT issuer (`examsauth.steply.uz`).

---

## Module: Writing (`app/modules/tests/writing/models.py`)

### `writing_exams`
- PK: String(64), linked to reading/listening tests via MockExam
- Unique: (year, sequence_number)

### `writing_results`
- PK: Integer, FK: user_id, exam_id, exam_attempt_id, practice_attempt_id
- **Missing**: unique constraint on (exam_attempt_id, exam_id) — unlike Reading/Listening

### `writing_answers`, `writing_scores`, `writing_feedbacks`
Hierarchical: exam → tasks → answers → scores + feedbacks

---

## Module: Speaking (`app/modules/tests/speaking/models.py`)

### `speaking_submissions`
Audio upload records per part per question. Multiple submissions per practice attempt.

### `speaking_ai_jobs`
AI grading job per practice attempt. Status: queued → running → done/failed.

### `speaking_ai_evaluations`
Per-part AI evaluation result with JSON payload (scores, feedback in Uzbek, speech metrics).

---

## Module: Notifications (`app/modules/notifications/models.py`)

### `notification_messages`
Outbound message queue. Status: pending → sent/failed. Idempotency key for deduplication.
**Index**: (status, next_attempt_at) — used by delivery worker

---

## Entity Relationship Summary

```
User (1) ──────────── (N) UserContact
     (1) ──────────── (1) UserProfile
     (1) ──────────── (N) UserSession
     (1) ──────────── (N) Identity (Google, Telegram)
     (1) ──────────── (N) UserSubscription ──── (1) SubscriptionPlan
     (1) ──────────── (N) BillingOrder ──────── (N) PromoCodeUsage
     (1) ──────────── (N) AICreditGrant ─────── (1) BillingOrder
     (1) ──────────── (N) MockRegistration ──── (1) ExamSession ── (1) MockExam
     (1) ──────────── (N) MockExamAttempt ───── (N) MockSkillAttempt
     MockExamAttempt  (1) ──────────────────── (1) MockExamResult
     MockExam ────────── (1) ReadingTest
              ────────── (1) ListeningTest
              ────────── (1) WritingExam
              ────────── (1) SpeakingTest ────── (1) SpeakingPart1_1/1_2/2/3
     PracticeAttempt (1) ── (N) WritingResult ── (N) WritingAnswer ── (N) WritingScore
                     (1) ── (N) SpeakingSubmission ── (1) SpeakingResult
                     (1) ── (1) SpeakingAIJob ── (N) SpeakingAIEvaluation
```

---

## Migration Overview

38 Alembic migrations from `0001_baseline` to `0037_tier_ai_limits`.

| Migration | Purpose |
|---|---|
| 0001 | Complete baseline schema |
| 0002 | Drop duplicate scope indexes |
| 0003 | OTP send limits table |
| 0004 | Exam session seats |
| 0005 | BigInt balance, private audio flag |
| 0006 | Remove organizations |
| 0007 | Plus/Pro monthly limits |
| 0008 | Enable SMS registration setting |
| 0009 | Global practice limits |
| 0010–0028 | Incremental feature additions (AI credits, audio segments, speaking, inPay, onboarding) |
| 0029 | User activity daily table |
| 0030 | Referral + tier config |
| 0031 | Cleanup premium tier alias |
| 0032–0034 | Notifications system |
| 0035 | Registration method tracking |
| 0036 | Email HTML broadcast |
| 0037 | Tier AI limits table |

---

## Known Database Issues

1. **Missing compound index** on `user_subscriptions(user_id, is_active, end_date)` — every entitlement check needs this.
2. **`ai_usage.job_id`** has no FK to `speaking_ai_jobs.id` — orphan rows on job deletion.
3. **`practice_attempts.result_id`** is a polymorphic soft reference (no FK) — integer pointing to either reading or listening result depending on skill.
4. **`billing_orders.product_id`** is a string with no FK — references different tables depending on product_type.
5. **`BillingOrder.id`** uses `String(36)` instead of native UUID — inconsistent with all other PK types.
6. **`MockSkillAttempt.submitted_at`** uses `DateTime` without timezone — all other timestamps use `DateTime(timezone=True)`.
7. **Three copies of `TimestampMixin`**: in `app/core/mixins.py`, `app/modules/auth/models.py`, and `app/modules/exams/auth/models.py`.
8. **`ExamVersion` and `OMRSubmission`** use old-style `Column(...)` instead of `Mapped/mapped_column` — inconsistent style.
9. **`ReferralCredit`** missing CHECK constraint: `amount_remaining >= 0 AND amount_remaining <= amount_total` (AICreditGrant has this).
10. **`ExamSession.seats_taken`** missing CHECK constraint: `seats_taken >= 0 AND (capacity IS NULL OR seats_taken <= capacity)`.
