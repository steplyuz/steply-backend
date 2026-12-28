# BUSINESS LOGIC DOCUMENTATION

## Domain Overview

Steply Backend is an **IELTS test preparation platform** for Uzbekistan market with:
- Practice sessions for all 4 IELTS skills (Reading, Listening, Writing, Speaking)
- Mock exams simulating real IELTS conditions
- AI-powered grading (Writing + Speaking)
- Subscription tiers (FREE / PLUS / PRO)
- Physical exam center registration

---

## User Roles

| Role | Access Level |
|---|---|
| `STUDENT` | Access own data, take tests, buy subscriptions |
| `TEACHER` | Student access + content management (future) |
| `ADMIN` | Full dashboard access, order management, user management |
| `SUPER_ADMIN` | Admin + financial reports + system settings |

---

## Subscription System

### Tiers
| Tier | Description |
|---|---|
| `FREE` | Default for all new users, limited access |
| `PLUS` | Paid tier with expanded skill access |
| `PRO` | Full access to all skills + maximum AI quota |

### Plan Configuration (`subscription_plans` table)
- `included_skills`: JSON array of `SkillType` values included in plan
- `ai_limit`: monthly AI usage units included
- `ai_enabled`: boolean flag
- `duration_days`: subscription validity
- Plans admin-configurable without code deployment

### Tier-based Access (`TierSkillAccess` table)
- Alternative to `included_skills` JSON for fine-grained per-tier control
- Both `plan_allows_skill()` and `TierSkillAccess` checked

### Entitlement Check Flow (`app/modules/billing/entitlements.py`)

```
1. get_active_subscription(user_id)
   → UserSubscription WHERE user_id=? AND is_active=True AND end_date > now
   → Returns tier (FREE if no active subscription)

2. plan_allows_skill(subscription, skill)
   → Check subscription_plans.included_skills JSON
   → Check TierSkillAccess table
   → Returns bool

3. enforce_practice_limit(user_id, skill, tier)
   → Count attempts this week/month
   → Compare against TierPracticeLimit.{weekly,monthly}_limit
   → Raises HTTP 429 if exceeded

4. enforce_ai_quota(user_id, usage_type)
   → SELECT subscription AI remaining (plan.ai_limit - used this month)
   → SELECT purchased credits (AICreditGrant WHERE credits_remaining > 0)
   → If subscription pool available: deduct there (UPDATE UserSubscription)
   → Else if purchased credits: deduct from oldest grant (UPDATE AICreditGrant)
   → Else: raise 402 Payment Required
   → Returns AIUsage record for rollback on failure
```

### Practice Limits
- `TierPracticeLimit` table: (tier, skill, period) → limit count
- Periods: `weekly` and `monthly`
- Shared pool across all skills for a tier (not per-skill)
- Admin-configurable limits without deployment

---

## AI Credit System

### AI Credit Sources
1. **Subscription pool**: monthly quota from `SubscriptionPlan.ai_limit`; resets on subscription renewal
2. **Purchased credits**: `AICreditGrant` from purchasing AI credit products; never expire

### Quota Enforcement (Atomic)
```python
# In enforce_ai_quota():
# 1. Try subscription pool first (atomic UPDATE)
result = await db.execute(
    UPDATE user_subscriptions
    SET ai_used = ai_used + 1
    WHERE id=? AND ai_used < plan.ai_limit
)
if result.rowcount == 1: return "subscription"

# 2. Fall back to purchased credits
result = await db.execute(
    UPDATE ai_credit_grants
    SET credits_remaining = credits_remaining - 1
    WHERE user_id=? AND credits_remaining > 0
    ORDER BY id LIMIT 1
)
if result.rowcount == 1: return "purchased"

# 3. No quota available
raise HTTP 402
```

**Note**: `SELECT...FOR UPDATE` is called but ignored by SQLite. Concurrency safety relies on WAL + SQLite's single-writer serialization, which may allow double-spend under burst load.

### Credit Refund
`refund_purchased_ai_units()`: on AI job failure, adds `credits_remaining` back to the grant used.

---

## Writing AI Grading

### Trigger
`POST /tests/writing/ai/grade`
1. `enforce_ai_quota(user, "writing")`
2. Create `AIUsage` record
3. Send writing answer text to OpenAI GPT-4o-mini with IELTS rubric prompt
4. Parse response: Task Achievement, Coherence, Lexical Resource, Grammatical Range scores (0-9)
5. Save `WritingScore` + `WritingFeedback` rows
6. On failure: `refund_purchased_ai_units()`

---

## Speaking AI Grading Pipeline

### Trigger
`POST /tests/speaking/ai/start` → `start_job()`
1. Validate all 3 parts have audio submissions
2. `enforce_ai_quota(user, "speaking")`
3. Create `SpeakingAIJob` (status=queued)
4. `BackgroundTask(run_job, job_id)`

### Background Job (`run_job()`)
```
1. Set job status = "running"
2. asyncio.Semaphore(4) — max 4 concurrent transcriptions
3. For each part (Part 1_1, 1_2, 2, 3):
   a. Load audio submission
   b. transcribe_audio() → STT provider
   c. speech_metrics() → WPM, pause count
4. For each part: grade_part(transcript, task_prompt) → OpenAI GPT-4o-mini
   - Scores: Fluency, Lexical Resource, Grammar, Pronunciation
5. Save SpeakingAIEvaluation per part
6. Set job status = "done"
7. On any exception: refund_purchased_ai_units(), set status = "failed"
```

### Speech Transcription Providers (`app/modules/tests/speaking/transcription.py`)
| Provider | Config | Timeout |
|---|---|---|
| OpenAI Whisper API | `STT_PROVIDER=openai` | 120s |
| AWS Transcribe | `STT_PROVIDER=aws` | 300s |
| Local faster-whisper | `STT_PROVIDER=local` | — |

Provider selected by `STT_PROVIDER` env var. Local provider uses a thread lock (singleton).

---

## Mock Exam Lifecycle

### Enrollment Check
```
has_active_enrollment(user_id, mock_exam_id)
→ MockRegistration WHERE user_id=? AND mock_exam_id=? AND status IN (confirmed, paid)
→ Returns bool
```

### Starting an Attempt
```
start_exam(user_id, mock_exam_id, session_id=None)

1. get active enrollment
2. Check no active attempt exists (AttemptStatus.in_progress)
3. Set allowed_duration_seconds from MockExam
4. Set expires_at = now + duration
5. INSERT MockExamAttempt with status=in_progress
6. scope_key = f"{user_id}:{mock_exam_id}:{session_id}"
   → Unique constraint on active_scope_key prevents double-start
   → IntegrityError handled gracefully (returns existing attempt)
```

### Submitting a Skill
```
submit_skill(user_id, attempt_id, skill, answers)

1. _get_owned_attempt(user_id, attempt_id)
   → Raises 404 if attempt belongs to different user (IDOR protection)
2. Validate attempt is in_progress and not expired
3. Grade skill based on type:
   - Reading/Listening: answer_key comparison → score
   - Writing: save text, mark pending AI grade
   - Speaking: save audio submissions, mark pending AI job
4. Save MockSkillAttempt(skill=skill, is_checked=True/False)
```

### Finishing an Exam
```
finish_exam_service(user_id, attempt_id)

1. _get_owned_attempt() — IDOR check
2. Check all 4 skills submitted
3. Calculate total score (average of skill scaled_scores)
4. Determine CEFR level from score
5. Create MockExamResult
6. Set attempt status = finished, is_finished = True
7. Clear active_scope_key (allows new attempt)
```

### Server-Side Timer
- `expires_at` set at start
- All submit/finish calls check `attempt.expires_at > now`
- `expire_mock_attempt()` admin endpoint forces expiry
- Expired attempts can't be submitted to (410 Gone)

---

## Practice Attempt Lifecycle

Simpler than mock exams — no enrollment required:
1. Check `plan_allows_skill(user, skill)` — 403 if tier doesn't include skill
2. Check `enforce_practice_limit(user, skill)` — 429 if weekly/monthly limit hit
3. Create `PracticeAttempt` with scope_key for uniqueness
4. User submits answers incrementally
5. Finish → grade → result stored
6. AI grading optional step after finish (for Writing/Speaking)

---

## Registration & Exam Delivery

### Application Flow (Physical Exam Center)
1. `GET /exams/apply/{slug}` → fetch session details + form schema
2. `POST /exams/apply/{slug}` with Cloudflare Turnstile token → create MockRegistration
3. Admin reviews application → CONFIRM or REJECT
4. On CONFIRM: generate `student_id` (MK-XXXXXX), `exam_access_id`, `qr_token`
5. Send confirmation via Telegram/SMS/Email

### Exam Day Login (CEFR Portal)
- Candidate logs in via `student_id` + `exam_access_id` (or MK-ID if enabled)
- Receives exam JWT (issuer=examsauth.steply.uz)
- Takes exam in isolated CEFR portal
- Exam portal submits results back to main API

---

## Billing & Payment Flow

### Order Creation
1. `POST /billing/orders` → create `BillingOrder` with status=pending
2. User pays via inPAY (online) or bank transfer (manual)

### Manual Payment (Receipt Upload)
1. `POST /billing/orders/{id}/receipt` → upload image/PDF
2. Magic byte validation (JPEG/PNG/PDF headers)
3. Admin reviews → approve or reject

### Online Payment (inPAY)
1. `BillingOrder` created → returns `provider_checkout_url`
2. User redirected to inPAY payment page
3. inPAY sends webhook `POST /billing/webhooks/inpay`
4. Webhook verifies HMAC-SHA256 signature
5. Order status updated → `activate_subscription()` or `create_ai_credit_grant()`

### Post-Payment Actions
- **Subscription purchase**: create `UserSubscription`, deactivate previous active subscription
- **AI credits purchase**: create `AICreditGrant` with `credits_total` and `credits_remaining`
- Notifications sent via Telegram bot (approve/reject buttons for admin)

---

## Promo Code System

| Field | Purpose |
|---|---|
| `discount_percent` | Percentage discount on order |
| `discount_amount` | Fixed amount discount |
| `activates_plan_id` | Grant free subscription (promo code as gift) |
| `max_usage` | Total uses across all users |
| `valid_from/until` | Date validity window |

Validation at `POST /billing/promo-codes/validate`: checks all constraints, returns discount details. Applied at order creation.

---

## Vocabulary Module

- Vocabulary items with UZ/EN definitions, example sentences, difficulty level
- Vocabulary sets (grouped lists) with student progress tracking
- Practice mode: flashcard-style with spaced repetition (future)

---

## Scoring & CEFR Mapping

### IELTS Band Scoring
- Reading/Listening: raw score → band scale (lookup table)
- Writing: AI grades 4 criteria (0-9), averaged
- Speaking: AI grades 4 criteria, averaged
- Overall: average of 4 skill bands, rounded to nearest 0.5

### CEFR Level Mapping
| IELTS Band | CEFR |
|---|---|
| 0-3.5 | A1-A2 |
| 4-4.5 | B1 |
| 5-5.5 | B2 |
| 6-6.5 | C1 |
| 7+ | C2 |

---

## Referral System

- `ReferralCredit` table tracks referred users + credit amounts
- Credits applied as discount on next purchase
- Logic in `app/modules/referrals/` (partially implemented)
