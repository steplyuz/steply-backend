# 06 — Biznes mantiq (Business Logic)

## 1. Obuna va billing tizimi

### Tarif darajalari

| Daraja | Ko'nikmalar | AI limit | Practice limit |
|--------|------------|----------|---------------|
| FREE | Reading, Listening, Writing | Oylik limit (TierAiLimit) | Haftalik/oylik (TierPracticeLimit) |
| PLUS | R, L, W, S | Obuna limiti + sotib olingan | Kengaytirilgan |
| PRO | R, L, W, S | Obuna limiti + sotib olingan | Kengaytirilgan |

### Entitlements tizimi (`entitlements.py`)

```
Tier aniqlash:
  1. Faol obuna → plan.tier
  2. Obuna yo'q → FREE

Ko'nikma ruxsati:
  1. plan.included_skills (JSON)
  2. → TierSkillAccess (DB override)
  3. → DEFAULT_SKILLS fallback

AI kvota:
  1. Oylik obuna limiti tekshiruvi
  2. → Sotib olingan kreditlar (FIFO depletion)
  3. → Referal bonus kredit (fallback)
  4. → HTTPException 403

Practice limit:
  1. TierPracticeLimit (haftalik/oylik)
  2. → GlobalPracticeUsageLog (per-attempt tracking)
  3. → Bepul test (is_free) → limitdan mustasno
```

### Buyurtma hayot sikli

```
PENDING_PAYMENT → (receipt upload / inPAY) → UNDER_REVIEW → PAID | REJECTED
                                            ↑ Telegram admin notification
PENDING_PAYMENT → CANCELLED (user cancel / timeout)

Approval qoidalari:
  - Self-approval prevention (reviewer ≠ owner)
  - Atomic claim: conditional UPDATE
  - _grant_entitlement(): subscription | AI credits | teacher credits | mock purchase
```

### inPAY integratsiya

```
1. Buyurtma yaratish → inPAY payment creation (API v2, idempotency key)
2. inPAY webhook → HMAC-SHA256 imzo tekshiruvi
   → payment.succeeded: auto-grant entitlement
   → payment.canceled: cancel order
3. Amount mismatch → xato log, order bloklanadi
4. Fallback: sync_order_payment (webhook o'tkazib yuborilsa)
```

### Promo kodlar

```
Validatsiya:
  - Kod mavjudligi, faolligi, muddati
  - max_usage tekshiruvi
  - Per-user unique usage (UNIQUE constraint)

Qo'llanilishi:
  - discount_percent YOKI discount_amount
  - activates_plan_id: avtomatik obuna aktivatsiyasi
  - Decimal-based hisoblash

Bekor qilish:
  - Order cancel → promo usage release
```

## 2. Imtihon tizimi

### Mock Exam hayot sikli

```
Sessiya yaratish (Admin):
  → MockExamSession: capacity, online/paper mode
  → Test IDlari tayinlash (R, L, W, S)

Ro'yxatdan o'tish:
  → MockRegistration: MK ID generatsiya
  → Seat reservation: atomic UPDATE (seats_taken < capacity)
  → Billing gate: PAID order kerak (pullik sessiyalar)
  → Race condition: IntegrityError retry (MK ID collision)

Check-in (Admin):
  → MockExamAttempt yaratish
  → Paper versiyalari biriktirish

Imtihon boshlash:
  → 4 MockSkillAttempt yaratish (R, L, W, S)
  → Server-side timer: expires_at = now + duration
  → Speaking test tasodifiy tayinlash

Ko'nikma javoblari:
  → Autosave: draft/answers persistence
  → Timer enforcement: ensure_mock_attempt_active()
  → Submit: score + mock update
  → IDOR protection: user_id filter

Yakunlash:
  → try_finalize_mock_attempt(): row-level locking
  → Skill holatlari: NOT_STARTED → IN_PROGRESS → CHECKING → COMPLETED
  → Overall score: 4 skill o'rtachasi → CEFR
  → Idempotent: FINALIZED natija o'zgarmaydi
```

### Baholash tizimi

#### Reading / Listening

```
Raw score (to'g'ri javoblar) → scale_listening_reading():
  35 savol uchun rasmiy jadval:
    0-9   → 0-37  (B1 dan quyi)
    10-17 → 38-50 (B1)
    18-27 → 51-64 (B2)
    28-35 → 65-75 (C1)
  Boshqa total uchun: proporsiya
```

#### Writing

```
AI grader (WritingAIGrader):
  1. Untrusted text: tasodifiy teg ichida, boshqaruv belgilari olib tashlanadi
  2. Rubrikalar: 1.1 (informal, 0-5), 1.2 (formal, 0-5), 2 (post/article, 0-6)
  3. Temperature=0, json_object response format
  4. Retry: 2 urinish, xato javob → tuzatish so'rovi
  5. Validatsiya: score range, criteria_comments, errors format
  
Human grader:
  → Admin panel orqali
  → result.grade_status: PENDING → AI_DRAFT → AI_FINAL → HUMAN_GRADED

Writing final score:
  → Task 1 (0-12) + Task 2 (0-24) = raw (0-36) → jadval → 0-75
```

#### Speaking

```
AI grader (grade_part):
  1. STT: audio → text (OpenAI Whisper / local / AWS Transcribe)
  2. Speech metrics: WPM, pauses, duration
  3. Rasmiy rubrikalar:
     1.1 (A1-A2, 0-5): 3 savol, mavzuga moslik
     1.2 (B1, 0-5): 3 savol, tasvirlash + fikr
     2 (B2, 0-5): 3 savol, mavhum mavzu
     3 (C1, 0-6): balanced argument, FOR/AGAINST
  4. Server-side clamping: rasmiy diapazon bo'yicha cheklash
     → Mavzuga mos 0 savol → 0-0
     → 1 savol → 0-1
     → 2 savol → 2-3
     → 3 savol → 2-5

Human grader:
  → submit_result(): atomic claim, urinish bo'yicha guruh
  → Natija barcha pending yozuvlarga nusxalanadi

Speaking final score:
  → 4 qism yig'indisi (0-21) → rasmiy jadval → 0-75
```

#### Overall

```
overall_cefr(sections):
  → 4 bo'lim (R, L, W, S) o'rtachasi
  → CEFR: C1 (65-75), B2 (51-64), B1 (38-50), B1 dan quyi (0-37)
```

## 3. Practice tizimi

```
Oqim:
  1. start_practice_attempt():
     → Test tekshiruvi (is_practice=True, is_active)
     → Mavjud IN_PROGRESS urinish → qaytarish
     → Scope key: user:skill:test:mode:part (unique)
     → enforce_practice_limit()
  
  2. save_practice_answer():
     → Timer tekshiruvi (expires_at)
     → upsert_answer() (atomic)
  
  3. finalize_practice():
     → Row-level lock
     → Score from saved answers
     → Result yaratish
     → Attempt → SUBMITTED

  4. Auto-expiry:
     → practice_state() chaqirilganda expires_at tekshiriladi
     → Expired → auto-finalize
```

## 4. AI xizmatlari

### Writing AI (`ai_grader.py`)

- Model: `settings.OPENAI_MODEL`
- Temperature: 0
- Retry: 2 urinish + xato tuzatish so'rovi
- Untrusted text: tasodifiy boundary tag ichida
- Validatsiya: `validate_evaluation()` → score range, format, criteria

### Speaking AI (`ai_service.py`)

- Job-based: queued → running → done/failed
- Background execution: `run_job()` via BackgroundTasks
- Credit deduction: `enforce_ai_quota()` (atomic, row-level lock)
- Error recovery: `release_speaking_usage()` (kredit qaytarish)
- Concurrency: `asyncio.Semaphore(4)` (transcription parallelism)

### STT Providers (`transcription.py`)

| Provider | Konfiguratsiya | Xususiyat |
|----------|---------------|-----------|
| openai | STT_BASE_URL, STT_API_KEY | Whisper API |
| local | WHISPER_MODEL_SIZE | faster-whisper, thread lock |
| aws | AWS_TRANSCRIBE_BUCKET | S3 upload → Transcribe → cleanup |

### Onboarding AI (`onboarding/service.py`)

- Personalized CEFR tayyorgarlik rejasi
- Student context → AI → PlanSchema validation
- Retry: 2 urinish
- Server-side validation: daily_minutes match, breakdown sum

## 5. Xabarnomalar tizimi

```
Oqim:
  queue_send() / emit_event()
    → notification_messages (QUEUED)
    → process_due() [worker]
    → channels.send() (SMS/Telegram/Email/In-App)
    → SENT / FAILED (retry with backoff)

Qayta urinish:
  → 1, 2, 4 ... daqiqa (1 soatgacha)
  → max_attempts gacha

Kanallar:
  - IN_APP: UserNotification jadvaliga yozish
  - SMS: Eskiz API
  - TELEGRAM: Bot orqali
  - EMAIL: Resend API (default) / Gmail OAuth

Broadcast:
  → Barcha faol foydalanuvchilar
  → 500 tadan batch
  → Marketing → opt-out tekshiruvi + unsubscribe havola

Obuna eslatmalari:
  → 3 kun oldin, 1 kun oldin, tugagandan keyin
  → Idempotent (ref-based dedup)
```

## 6. Referal tizimi

```
Oqim:
  1. ensure_code() → 8 belgili tasodifiy kod
  2. attach_referral() → ro'yxatdan o'tishda (PENDING)
  3. qualify_referral() → onboarding tugaganda
     → Row-level lock (race prevention)
     → reward_credits → ReferralCredit (FIFO, expires_at)
     → reward_tier_days → UserSubscription
     → emit_event("referral_rewarded")
  4. consume_bonus_credit() → AI kvota tugaganda fallback
  5. void_referral() → admin bekor qilish, kreditlar nolga
```

## 7. Faollik tracking

```
ActivityService.heartbeat():
  → Frontend har ~60s da chaqiradi
  → UserActivityDaily: kunlik yozuv (Asia/Tashkent timezone)
  → MAX_GAP_SECONDS = 120: uzilish > 120s hisobga olinmaydi
  → active_seconds: haqiqiy faol vaqt
  → IntegrityError → tashlanadi (parallel tab)
```
