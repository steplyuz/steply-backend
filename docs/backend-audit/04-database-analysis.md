# 04 — Ma'lumotlar bazasi tahlili (Database Analysis)

## Ma'lumotlar bazasi konfiguratsiyasi

| Muhit | DB | Driver | Xususiyatlar |
|-------|-----|--------|-------------|
| Development | SQLite | aiosqlite | WAL, FK=ON, busy_timeout=15s |
| Production | PostgreSQL | asyncpg | — |

### SQLite pragmalar (`app/core/database.py`)
```
PRAGMA foreign_keys = ON
PRAGMA journal_mode = WAL
PRAGMA busy_timeout = 15000
```

## Alembic migratsiyalar

37 versiya (`migrations/versions/`):
- `0001_baseline.py` — Boshlang'ich sxema
- `0002` — Dublikat indekslarni olib tashlash
- `0003` — OTP yuborish limitlari
- `0004` — Imtihon sessiya o'rindiqlari
- `0005` — BigInt balans, shaxsiy audio
- ... (37 gacha)

**Muhim**: `init_db()` faqat dev/test muhitda ishlaydi. Production'da Alembic head versiyasi tekshiriladi va mos kelmasa xato ko'tariladi.

## Asosiy jadvallar va munosabatlar

### Auth moduli (6 jadval)

```
users
├── id: UUID (PK)
├── global_role: STUDENT|ADMIN|SUPER_ADMIN|TEACHER
├── telegram_user_id: BigInteger (nullable, unique)
├── registration_method: str
├── is_active: Boolean
└── force_password_change: Boolean

user_profiles (1:1 → users)
├── user_id: UUID (FK → users.id)
├── full_name, username (unique), avatar_url
├── birth_date, gender, language, timezone
└── onboarding_completed: Boolean

user_contacts (N:1 → users)
├── user_id: UUID (FK)
├── contact_type: EMAIL|PHONE
├── value: String (unique per type)
├── is_verified, is_primary
└── UNIQUE(contact_type, value)

identities (N:1 → users)
├── user_id: UUID (FK)
├── provider: String (telegram, google)
├── provider_user_id: String
└── UNIQUE(provider, provider_user_id)

user_sessions (N:1 → users)
├── session_family_id: UUID
├── rotated_from_id: Integer (self-ref)
├── refresh_token_hash: String
├── expires_at, is_revoked
└── device_info: JSON

verification_codes
├── code_hash, encrypted_code
├── target, purpose, ip_address
├── send_count, expires_at
└── telegram_user_id, bot_token (nullable)
```

### Billing moduli (15+ jadval)

```
subscription_plans
├── tier: FREE|PLUS|PRO
├── price, duration_days
├── ai_limit, exam_limit
├── included_skills: JSON
└── discount_percent

user_subscriptions (N:1 → users)
├── plan_id: FK → subscription_plans
├── start_date, end_date
└── is_active

billing_orders (N:1 → users)
├── order_type: SUBSCRIPTION|AI_CREDITS|TEACHER_REVIEW_CREDITS|FULL_EXAM|MOCK_EXAM
├── amount, currency
├── status: PENDING_PAYMENT → UNDER_REVIEW → PAID|REJECTED|CANCELLED
├── payment_method, inpay_payment_id
├── receipt_url, promo_code_id
└── reviewed_by: FK → users (self-review prevention)

ai_usage (N:1 → users)
├── feature: writing|speaking
├── job_id, billing_source
└── purchased_units

ai_credit_grants / teacher_review_credit_grants
├── user_id, amount_total, amount_remaining
└── order_id, expires_at

promo_codes
├── code (unique), discount_percent/amount
├── max_usage, used_count
├── activates_plan_id
└── valid_from, valid_until

tier_practice_limits
├── tier, skill
├── weekly_limit, monthly_limit
└── Admin-managed

tier_ai_limits / tier_analysis_limits
└── tier, monthly_limit
```

### Tests moduli

```
reading_tests → reading_parts → reading_questions → reading_options
reading_results (N:1 → users, FK → reading_tests)

listening_tests → listening_parts → listening_questions → listening_question_options
                                 → listening_part_options
listening_results (N:1 → users, FK → listening_tests)

writing_exams → writing_tasks
writing_results → writing_answers (N:1)

speaking_tests → speaking_part_11, speaking_part_12, speaking_part_2, speaking_part_3
speaking_submissions (N:1 → users)
speaking_results (N:1 → speaking_submissions)
speaking_ai_jobs → speaking_ai_evaluations
speaking_recording_drafts (chunk-based upload)
```

### Exams moduli

```
mock_exam_sessions
├── title, online_mode, paper_mode
├── capacity, seats_taken (atomic increment)
├── exam_date, registration_deadline
└── assigned test IDs (reading, listening, writing, speaking)

mock_registrations
├── user_id, session_id, mk_id (unique)
├── status: REGISTERED → CHECKED_IN → COMPLETED
└── order_id (FK → billing_orders)

mock_exam_attempts (N:1 → users)
├── session_id, started_at, expires_at
├── is_finished, finalized_at
└── overall_score, cefr_level

mock_skill_attempts (N:1 → mock_exam_attempts)
├── skill: READING|LISTENING|WRITING|SPEAKING
├── raw_score, scaled_score, cefr_level
├── is_checked, submitted_at
└── speaking_test_id (FK)

practice_attempts (N:1 → users)
├── skill, test_id, mode
├── part_number, started_at, expires_at
├── status: IN_PROGRESS → SUBMITTED|EXPIRED
└── active_scope_key (unique, race prevention)

attempt_answers (N:1 → practice/mock attempts)
├── question_number, question_id
└── answer: JSON
```

### Exam Paper moduli

```
exam_versions
├── module: READING|LISTENING|SPEAKING
├── exam_id, version, is_locked
└── content_hash, questions_snapshot

paper_answer_keys
paper_answer_sheets
paper_answer_sheet_entries
```

### Notifications moduli

```
notification_templates
├── code (unique), channel, subject, body
└── html_body, is_active

notification_rules
├── event_code, channel, template_code
└── is_active

notification_messages
├── channel: IN_APP|SMS|TELEGRAM|EMAIL
├── recipient, subject, body, html_body
├── status: QUEUED → SENT|FAILED|CANCELLED
├── attempts, max_attempts, next_attempt_at
├── idempotency_key (unique), provider_message_id
└── email_account_id (FK)

user_notifications (in-app inbox)
notification_opt_outs
email_accounts (Gmail OAuth)
```

### Boshqa jadvallar

```
referral_codes (user_id, code unique)
referrals (referrer_id, referred_id, status)
referral_credits (user_id, amount_remaining, expires_at)
referral_settings (singleton, id=1)

onboarding_profiles (1:1 → users)
├── cefr_taken, cefr_level, estimated_level
├── target_level, strengths, weaknesses
├── daily_hours, teacher_hours
├── plan: JSON (AI-generated)
└── exam_date_id

exam_dates (admin-managed)

user_activity_daily
├── user_id, day (unique together)
├── active_seconds, heartbeats
└── last_seen_at

system_settings (key-value store)
```

## Indekslar va constraintlar

- **UUID primary keys**: Barcha asosiy user-facing jadvallar
- **Integer PK**: result, attempt, notification jadvallar
- **Unique constraints**: username, contact (type + value), mk_id, promo code, referral code, idempotency_key
- **Foreign key cascades**: O'chirish kaskadlari explicit (test → parts → questions)
- **Composite unique**: `active_scope_key` (practice attempt race prevention)

## Ma'lumotlar muvofiqligi

1. **Atomic seat reservation**: `UPDATE ... WHERE seats_taken < capacity`
2. **Conditional UPDATE**: Order approval, submission evaluation, draft finalization
3. **Row-level locking**: `with_for_update(skip_locked=True)` notification processing, referral qualification
4. **Savepoint**: `begin_nested()` notification event processing
5. **Idempotency keys**: Promo usage, notifications, webhooks
6. **SQLite compatibility**: WAL mode, busy_timeout, FOR UPDATE → serialized writes
