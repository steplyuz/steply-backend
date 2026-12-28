# 03 — API Endpointlar (API Deep Analysis)

## Umumiy ko'rinish

Barcha endpointlar `/api/v1` prefiksi ostida. ~201 endpoint, 36+ router. Production'da docs/redoc o'chirilgan.

## Auth moduli (`/auth`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| POST | /auth/register | Ro'yxatdan o'tish (telefon/email) | — |
| POST | /auth/login | Login (telefon/email + parol) | — |
| POST | /auth/refresh | Access token yangilash | Refresh token |
| POST | /auth/logout | Chiqish (sessiya bekor) | ✓ |
| POST | /auth/password/change | Parol o'zgartirish | ✓ |
| POST | /auth/password/forgot | Parolni tiklash so'rovi | — |
| POST | /auth/password/reset | Parolni tiklash (token) | — |
| POST | /auth/otp/send | OTP yuborish (SMS/Telegram) | — |
| POST | /auth/otp/verify | OTP tasdiqlash | — |
| POST | /auth/telegram/register/start | Telegram bot orqali boshlash | Internal |
| POST | /auth/telegram/register/code | Telegram tasdiqlash kodi | Internal |
| POST | /auth/telegram/register/contact | Telefon tasdiqlash | Internal |
| GET | /auth/telegram/authorize | Telegram OIDC boshlanishi | — |
| GET | /auth/telegram/callback | Telegram OIDC callback | — |
| GET | /auth/google/sign-in | Google Sign-In id_token | — |
| POST | /auth/captcha/verify | Cloudflare Turnstile CAPTCHA | — |

## Users moduli (`/users`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| GET | /users/me | Joriy profil | ✓ |
| PATCH | /users/me | Profilni yangilash | ✓ |
| POST | /users/me/avatar | Avatar yuklash | ✓ |
| DELETE | /users/me/avatar | Avatar o'chirish | ✓ |
| GET | /users/me/contacts | Kontaktlar ro'yxati | ✓ |
| POST | /users/me/contacts | Kontakt qo'shish | ✓ |
| DELETE | /users/me/contacts/{id} | Kontakt o'chirish | ✓ |
| POST | /users/me/contacts/{id}/verify | Kontaktni tasdiqlash | ✓ |
| POST | /users/me/contacts/{id}/primary | Birlamchi qilish | ✓ |
| GET | /users/me/sessions | Aktiv sessiyalar | ✓ |
| DELETE | /users/me/sessions/{id} | Sessiyani bekor qilish | ✓ |

## Billing moduli (`/billing`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| GET | /billing/plans | Tarif rejalar | ✓ |
| POST | /billing/plans | Tarif reja yaratish | Admin |
| PUT | /billing/plans/{id} | Tarif reja yangilash | Admin |
| DELETE | /billing/plans/{id} | Tarif reja o'chirish | Admin |
| GET | /billing/products | Mahsulotlar | ✓ |
| POST | /billing/products | Mahsulot yaratish | Admin |
| PUT | /billing/products/{id} | Mahsulot yangilash | Admin |
| POST | /billing/orders | Buyurtma yaratish | ✓ |
| GET | /billing/orders | Buyurtmalar ro'yxati | ✓ |
| GET | /billing/orders/{id} | Buyurtma tafsilotlari | ✓ |
| POST | /billing/orders/{id}/receipt | Chek yuklash | ✓ |
| POST | /billing/orders/{id}/cancel | Buyurtmani bekor qilish | ✓ |
| POST | /billing/orders/{id}/approve | Buyurtmani tasdiqlash | Admin |
| POST | /billing/orders/{id}/reject | Buyurtmani rad etish | Admin |
| POST | /billing/inpay/webhook | inPAY webhook | Signature |
| GET | /billing/subscription | Joriy obuna holati | ✓ |
| GET | /billing/entitlements | Foydalanuvchi ruxsatlari | ✓ |
| GET | /billing/promo-codes | Promo kodlar | Admin |
| POST | /billing/promo-codes | Promo kod yaratish | Admin |
| POST | /billing/promo-codes/validate | Promo kod tekshirish | ✓ |
| GET | /billing/payment-details | To'lov ma'lumotlari | ✓ |
| PUT | /billing/payment-details | To'lov ma'lumotlari (admin) | Admin |
| POST | /billing/telegram/review | Telegram orqali ko'rib chiqish | Internal |
| GET | /billing/summary | Moliyaviy hisobot | Admin |

## Tests moduli

### Reading (`/tests/reading`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| GET | /tests/reading | Testlar ro'yxati | ✓ |
| POST | /tests/reading | Test yaratish | Admin |
| GET | /tests/reading/{id} | Test tafsilotlari | ✓ |
| PUT | /tests/reading/{id} | Test yangilash | Admin |
| DELETE | /tests/reading/{id} | Test o'chirish | Admin |
| POST | /tests/reading/{id}/submit | Javob yuborish | ✓ |
| GET | /tests/reading/results | Foydalanuvchi natijalari | ✓ |
| POST | /tests/reading/{id}/lock | Versiyani qulflash | Admin |
| POST | /tests/reading/{id}/mini-tests | Mini-test yaratish | Admin |

### Listening (`/exams/listening`)

Reading bilan bir xil kontrakt: CRUD, submit, results, lock, mini-tests, audio upload.

### Writing (`/tests/writing`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| POST | /tests/writing/{id}/submit | Yozma javob yuborish | ✓ |
| POST | /tests/writing/results/{id}/ai-grade | AI baholash | ✓ |
| POST | /tests/writing/results/{id}/grade | Ekspert baholash | Admin |
| POST | /tests/writing/results/{id}/teacher-check | O'qituvchi tekshiruvi | ✓ |
| GET | /tests/writing/results/{id}/pdf | PDF hisobot | ✓ |
| GET | /tests/writing/pending | Baholash navbati | Admin |

### Speaking (`/tests/speaking`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| POST | /tests/speaking/submissions/upload | Audio yuklash | ✓ |
| POST | /tests/speaking/drafts/{id}/chunk | Audio chunk yuklash | ✓ |
| POST | /tests/speaking/drafts/{id}/finalize | Recording yakunlash | ✓ |
| POST | /tests/speaking/results/{id}/submit | Ekspert baholash | Admin |
| GET | /tests/speaking/pending | Baholash navbati | Admin |
| POST | /tests/speaking/ai/start | AI baholash boshlash | ✓ |
| GET | /tests/speaking/ai/{attempt_id} | AI baholash holati | ✓ |

## Exams moduli

### Mock Exam (`/exams/mock`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| GET | /exams/mock/sessions | Imtihon sessiyalari | ✓ |
| POST | /exams/mock/sessions | Sessiya yaratish | Admin |
| POST | /exams/mock/register | Ro'yxatdan o'tish | ✓ |
| POST | /exams/mock/check-in | Check-in | Admin |
| POST | /exams/mock/start | Imtihon boshlash | ✓ |
| POST | /exams/mock/submit | Ko'nikma javoblarini yuborish | ✓ |
| POST | /exams/mock/finish | Imtihonni yakunlash | ✓ |
| GET | /exams/mock/results | Natijalar | ✓ |
| POST | /exams/mock/{id}/grade | Manual baholash | Admin |

## Practice (`/practice`)

| Metod | Yo'l | Tavsif | Auth |
|-------|------|--------|------|
| POST | /practice/start | Practice boshlash | ✓ |
| POST | /practice/save | Javob saqlash | ✓ |
| POST | /practice/submit | Yakunlash va baholash | ✓ |
| GET | /practice/state | Holat tekshirish | ✓ |

## Boshqa modullar

### Notifications (`/notifications`)
- CRUD: shablonlar, qoidalar, xabarlar
- POST /notifications/send — Xabar yuborish (admin)
- POST /notifications/broadcast — Ommaviy xabar (admin)
- GET /notifications/unsubscribe — Obunadan chiqish (token)
- GET /notifications/inbox — Foydalanuvchi xabarlari

### Activity (`/activity`)
- POST /activity/heartbeat — Faollik heartbeat

### Onboarding (`/onboarding`)
- GET/PATCH /onboarding/profile — Onboarding profili
- POST /onboarding/plan — AI reja generatsiyasi
- GET/POST /onboarding/exam-dates — Imtihon sanalari

### Referral (`/referral`)
- GET /referral/summary — Foydalanuvchi referal holati
- POST /referral/adjust — Admin kredit boshqaruvi

### Admin (`/admin`)
- GET /admin/stats — Statistika
- GET /admin/users — Foydalanuvchilar ro'yxati
- GET /admin/export — Excel eksport
- Mounted: FastAdmin panel at `/admin`

## API versiyalash

Barcha endpointlar `/api/v1` prefiksi ostida. Hozirda faqat v1 mavjud.

## Rate Limiting

slowapi orqali: `memory://` (dev) yoki `redis://` (prod). IP-asosli, `TRUST_PROXY_HEADERS` bilan proxy-safe.

## Xatolik formati

```json
{
  "code": "auth.login.401",
  "detail": "Noto'g'ri parol",
  "errors": []
}
```

`code` — route name + status code (masalan: `auth.login.401`), barqaror API kontrakt.
