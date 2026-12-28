# EXTERNAL SERVICES & INTEGRATIONS

## Overview

| Service | Purpose | Required | Config Key |
|---|---|---|---|
| OpenAI API | Writing grading + Speaking transcription | Optional | `OPENAI_API_KEY` |
| AWS Transcribe + S3 | Alternative STT | Optional | `AWS_*` |
| faster-whisper | Local STT | Optional | auto-detect |
| Eskiz SMS | OTP delivery via SMS | Optional | `ESKIZ_*` |
| Resend API | Transactional email | Optional | `RESEND_API_KEY` |
| Gmail OAuth | Broadcast email | Optional | `GMAIL_*` |
| inPAY | Online payments | Optional | `INPAY_*` |
| Telegram Bot (aiogram) | Notifications + OTP | Optional | `TELEGRAM_BOT_TOKEN` |
| Telegram OIDC | Social login | Optional | `TELEGRAM_OIDC_*` |
| Google Sign-In | Social login | Optional | `GOOGLE_CLIENT_ID` |
| Cloudflare Turnstile | CAPTCHA | Optional | `TURNSTILE_SECRET_KEY` |

---

## OpenAI (`app/modules/tests/*/ai_service.py`, `transcription.py`)

### Writing Grading
- **Model**: `gpt-4o-mini`
- **Endpoint**: `POST /chat/completions`
- **Prompt**: IELTS rubric with task type context (Task 1 or Task 2)
- **Response**: JSON with 4 criterion scores + feedback text
- **Timeout**: None specified (default httpx timeout)
- **Error handling**: Exception bubbles up, credit refunded

### Speaking Transcription
- **API**: Whisper (`POST /audio/transcriptions`)
- **Model**: `whisper-1`
- **Timeout**: 120 seconds
- **Max retries**: 2
- **Audio format**: sent as multipart file upload
- **Error**: raises `TranscriptionError` on failure

### Speech Metrics Post-processing
After transcription, `speech_metrics()` computes:
- **WPM** (words per minute): `word_count / duration_seconds * 60`
- **Pause count**: count of `...` or `[pause]` patterns in transcript
- Stored in `SpeakingAIEvaluation.speech_metrics` JSON field

---

## AWS Transcribe + S3

### Configuration
```
AWS_ACCESS_KEY_ID
AWS_SECRET_ACCESS_KEY
AWS_REGION
AWS_S3_BUCKET
```

### Transcription Flow
```python
# In transcription.py (aws provider):
# 1. Upload audio to S3
s3.upload_fileobj(audio_buffer, bucket, key)

# 2. Start transcription job
transcribe.start_transcription_job(
    TranscriptionJobName=unique_job_id,
    Media={"MediaFileUri": s3_uri},
    MediaFormat=audio_format,
    LanguageCode="en-US"
)

# 3. Poll for completion (asyncio.to_thread)
while status == "IN_PROGRESS":
    await asyncio.sleep(5)
    status = transcribe.get_transcription_job(...)

# 4. Download transcript JSON from S3
# 5. Cleanup: delete S3 file (in finally block)
```

**Blocking I/O**: `boto3` is synchronous; run in `asyncio.to_thread()`.
**Timeout**: 300 seconds total.
**Cleanup**: S3 file deleted even on failure (`finally` block).

---

## Local faster-whisper

### Configuration
- `STT_PROVIDER=local`
- Model size configurable via `LOCAL_WHISPER_MODEL` (default: `base`)
- Runs on CPU (no GPU required)

### Thread Safety
```python
# Singleton with thread lock
_whisper_model: WhisperModel | None = None
_whisper_lock = threading.Lock()

def get_whisper_model():
    global _whisper_model
    with _whisper_lock:
        if _whisper_model is None:
            _whisper_model = WhisperModel(LOCAL_WHISPER_MODEL)
        return _whisper_model
```

Wrapped in `asyncio.to_thread()` for non-blocking execution.
**Limitation**: Only one transcription at a time (lock serializes).

---

## Eskiz SMS (`app/modules/notifications/providers/eskiz.py`)

Uzbekistan SMS provider for OTP delivery.

### Configuration
```
ESKIZ_EMAIL
ESKIZ_PASSWORD
ESKIZ_FROM
```

### Auth Flow
1. POST to Eskiz API with credentials → JWT token
2. Token cached with TTL
3. Auto-refresh on 401 response

### Send OTP
```
POST /message/sms/send
{
  "mobile_phone": "+998XXXXXXXXX",
  "message": "Steply: {code}",
  "from": "steply"
}
```

### Error Handling
- `httpx.AsyncClient` with timeout=30s
- On network error: raises `SmsDeliveryError`
- Used for: phone OTP login, phone OTP registration, password reset

---

## Resend API (`app/modules/notifications/providers/resend.py`)

Transactional email provider.

### Configuration
```
RESEND_API_KEY
RESEND_FROM_EMAIL
```

### Usage
- Send verification emails, subscription confirmations
- Uses Resend Python SDK
- Called from notification queue worker

---

## Gmail OAuth (`app/modules/notifications/providers/gmail.py`)

For broadcast email campaigns (not transactional).

### Configuration
```
GMAIL_CLIENT_ID
GMAIL_CLIENT_SECRET
GMAIL_REFRESH_TOKEN
GMAIL_FROM_EMAIL
```

### Flow
1. Use OAuth2 refresh_token to get access_token
2. Send via Gmail API (send endpoint)
3. Supports HTML email body

### Limitation
- 500/day send limit per Gmail account
- Used for broadcast (newsletters), not for transactional OTPs

---

## inPAY Payment Gateway (`app/modules/billing/`)

Uzbek online payment aggregator.

### Configuration
```
INPAY_MERCHANT_ID
INPAY_SECRET_KEY
INPAY_API_URL
```

### Order Creation Flow
1. App creates `BillingOrder` locally
2. POST to inPAY API: order amount, merchant_id, callback_url
3. inPAY returns `checkout_url` stored in `BillingOrder.provider_checkout_url`
4. User redirected to inPAY payment page

### Webhook Verification
```python
# POST /billing/webhooks/inpay
signature = request.headers.get("X-inPay-Signature")
payload = await request.body()
expected = hmac.new(INPAY_SECRET_KEY, payload, sha256).hexdigest()
assert hmac.compare_digest(expected, signature)  # timing-safe
```

### Timestamp Tolerance
- inPAY sends timestamp in webhook payload
- App checks `abs(webhook_timestamp - now) < 300` seconds
- Prevents replay attacks

---

## Telegram Bot (aiogram 3.24.0)

### Configuration
```
TELEGRAM_BOT_TOKEN
TELEGRAM_BOT_WEBHOOK_URL (optional, for webhook mode)
```

### Bot Startup
- **Webhook mode** (production): registers webhook at `TELEGRAM_BOT_WEBHOOK_URL/bot/webhook`
- **Polling mode** (development): `asyncio.create_task(dp.start_polling(bot))`
- Started in FastAPI lifespan if `TELEGRAM_BOT_TOKEN` configured

### Capabilities
1. **OTP delivery**: sends OTP code as Telegram message during phone registration
2. **Admin notifications**: billing order approved/rejected with inline keyboard buttons
3. **User registration via bot**: multi-step registration flow via internal API calls
4. **Order action buttons**: Admin can approve/reject orders directly from Telegram

### Internal API Integration
Bot calls `POST /auth/internal/telegram/register/*` endpoints with `INTERNAL_API_TOKEN` for registration flow.

---

## Telegram OIDC (Social Login)

### Configuration
```
TELEGRAM_OIDC_CLIENT_ID
TELEGRAM_OIDC_CLIENT_SECRET
TELEGRAM_OIDC_REDIRECT_URI
```

### PKCE Flow
1. App generates `code_verifier` (random 32 bytes), `code_challenge = sha256(verifier)`
2. `state` = random UUID, `nonce` = random UUID
3. All stored Fernet-encrypted in `telegram_oidc_transactions`
4. User redirected to Telegram with `state`, `nonce`, `code_challenge`
5. Callback: Telegram sends back `code`, `state`
6. App exchanges `code` for JWT (with `code_verifier`)
7. JWT verified: RS256 only (`alg:none` rejected), audience, nonce checked
8. `state_hash` claimed atomically (UPDATE WHERE used_at IS NULL)

---

## Google Sign-In

### Configuration
```
GOOGLE_CLIENT_ID
```

### Flow
1. Frontend uses Google Identity Services (popup)
2. Google sends `credential` JWT to frontend
3. `POST /auth/google/sign-in` with credential
4. App verifies using `google-auth` library (fetches Google JWKS, RS256 only)
5. Checks `email_verified=True` (rejects unverified emails)
6. Creates/links `Identity(provider="google", provider_user_id=google_sub)`

---

## Cloudflare Turnstile (CAPTCHA)

### Configuration
```
TURNSTILE_SECRET_KEY
```

### Usage
- Applied only to exam registration endpoint (`POST /exams/apply/{slug}`)
- Frontend collects Turnstile response token
- Backend verifies with Cloudflare API: `POST https://challenges.cloudflare.com/turnstile/v0/siteverify`
- On failure: 403 Forbidden with `CAPTCHA_FAILED` error code

---

## Service Resilience Summary

| Service | Timeout | Retry | Fallback |
|---|---|---|---|
| OpenAI Whisper STT | 120s | 2 | Switch STT_PROVIDER |
| AWS Transcribe | 300s | No | S3 cleanup in finally |
| Local Whisper | No limit | No | Thread-serialized |
| Eskiz SMS | 30s | No | Manual OTP delivery |
| inPAY | Default | No | Manual receipt |
| Telegram Bot | — | aiogram retry | Log + skip |
| Resend | Default SDK | No | Gmail fallback |

---

## Background Task Architecture

Steply uses **FastAPI BackgroundTasks** (not Celery/Redis queues) for async operations:

```python
# In speaking AI route:
background_tasks.add_task(run_job, job_id=job.id, db_session=db)
```

**Implications**:
- Background tasks run in-process (same event loop)
- No persistent queue — crash loses pending jobs
- Job status tracked in DB (`SpeakingAIJob.status`)
- No retry logic for crashed jobs
- Recommendation: consider Celery/ARQ for reliability in production
