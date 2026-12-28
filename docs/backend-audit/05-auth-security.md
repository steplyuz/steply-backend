# 05 — Autentifikatsiya va xavfsizlik (Authentication & Security)

## Autentifikatsiya arxitekturasi

### JWT token tizimi

| Parametr | Qiymat |
|----------|--------|
| Algoritm | HS256 |
| Issuer | `auth.steply.uz` (domen-locked) |
| Audience | Multi-audience (`["steply.uz", "api.steply.uz"]`) |
| Token turlari | access, refresh |
| Himoyalangan claimlar | exp, iat, iss, sub, aud, jti, type (override mumkin emas) |

### Parol hashlash

| Parametr | Qiymat |
|----------|--------|
| Algoritm | Argon2id |
| time_cost | 2 |
| memory_cost | 102400 (100 MB) |
| parallelism | 4 |

### Token uzatish tartibi

1. **Cookie-first**: httpOnly, Secure, SameSite cookie
2. **Bearer fallback**: `Authorization: Bearer <token>` (mobil ilovalar uchun)

### Sessiya boshqaruvi

```
UserSession jadvali:
├── session_family_id: UUID — sessiya oilasi (rotation tracking)
├── rotated_from_id: Integer — oldingi sessiya (refresh chain)
├── refresh_token_hash: String — hash qilingan refresh token
├── expires_at: DateTime — muddati
├── is_revoked: Boolean — bekor qilinganmi
└── device_info: JSON — qurilma ma'lumoti
```

**Refresh token rotation**: Har yangilashda yangi sessiya yaratiladi, eski sessiya bekor qilinadi.

### Auth dependency zanjiri (`dependencies.py`)

```python
get_current_user(request):
  1. Token aniqlash: cookie → bearer header
  2. JWT decode va tekshirish (iss, aud, exp, type)
  3. User mavjudligi: db.get(User, sub)
  4. Sessiya tekshiruvi: is_revoked=False, expires_at > now
  5. force_password_change blokirovkasi
  → User obyekti qaytaradi
```

**force_password_change**: Majburiy parol o'zgartirish bayragi. Faqat parol o'zgartirish endpointi ruxsat etiladi, qolgan barcha routelar bloklanadi.

## Tashqi autentifikatsiya

### Telegram OIDC (Authorization Code + PKCE)

```
1. /auth/telegram/authorize → state_hash + nonce_hash + encrypted(code_verifier)
   → DB: TelegramOIDCTransaction (TTL bilan)
   → Redirect: Telegram OAuth sahifasi

2. Telegram callback → /auth/telegram/callback
   → state tekshiruvi (hash solishtirish)
   → Authorization code → access_token almashish
   → Token'dan user info olish
   → Identity yaratish yoki mavjud user'ni topish
```

### Google Sign-In

```
1. Frontend → Google Sign-In → id_token
2. POST /auth/google/sign-in {id_token}
   → Google public key'lar bilan tekshirish
   → email_verified tekshiruvi
   → Identity yaratish yoki mavjud user'ni topish
```

### Telegram Bot registratsiyasi

```
1. Frontend → start_token yaratish → bot havolasi
2. Bot /start → backend /register/start (Internal API)
   → telegram_user_id bog'lash
3. Telefon tasdiqlash → /register/contact
4. OTP → /register/code → 6 raqamli kod
```

## OTP (One-Time Password) tizimi

| Parametr | Qiymat |
|----------|--------|
| Uzunlik | 6 raqam |
| Muddati | Konfiguratsiya orqali |
| Yuborish | SMS (Eskiz) yoki Telegram bot |
| Saqlash | code_hash + encrypted_code |
| Limit | OtpSendLimit: IP + target + purpose bo'yicha |
| Encryption | Fernet (HKDF derived key) |

## CSRF himoyasi

```python
csrf_middleware:
  1. Faqat mutatsiya so'rovlari (POST, PUT, PATCH, DELETE)
  2. Cookie-based auth uchun: X-CSRF-Token header tekshiruvi
  3. Bearer token auth → CSRF kerak emas
  4. Webhook/internal endpointlar istisno
```

## Xavfsizlik sarlavhalari

```
X-Content-Type-Options: nosniff
X-Frame-Options: DENY
Referrer-Policy: strict-origin-when-cross-origin
X-XSS-Protection: 1; mode=block
```

## Admin himoyasi

### IP Allowlist

```python
admin_guard_middleware:
  1. /admin/* so'rovlari uchun IP tekshiruvi
  2. ADMIN_IP_ALLOWLIST sozlamasi
  3. Ruxsat etilmagan IP → 403
```

### Login throttling

FastAdmin panel uchun login urinishlari cheklanadi.

### Role-based access

```python
require_role("ADMIN", "SUPER_ADMIN"):
  → Case-insensitive role tekshiruvi
  → 403 agar ruxsat yo'q

ensure_force_allowed(user):
  → force=True faqat SUPER_ADMIN uchun
```

## Webhook xavfsizligi

### inPAY Webhook

```python
1. HMAC-SHA256 imzo tekshiruvi
2. Timestamp tolerance: 5 daqiqa
3. Idempotency: webhook_id + payment_id
4. Amount mismatch detection
```

### Internal API

```python
X-Internal-Token: shared secret
  → Telegram bot → backend API muloqoti
  → process_notifications.py → backend API
```

## Fayl yuklash xavfsizligi

| Tekshiruv | Qo'llaniladi |
|-----------|-------------|
| Magic-byte validatsiya | Avatar (JPG/PNG/WebP), Audio (WAV/OGG/MP3/WebM/M4A), Receipt |
| Hajm limiti | Avatar: 5MB, Audio: 100MB, Receipt: configurable |
| Fayl nomi generatsiyasi | `secrets.token_hex(16) + ext` (server-generated) |
| Path traversal himoya | `private_path()` → resolve() + parent tekshiruvi |
| Kengaytma tekshiruvi | `safe_suffix()` → allowlist + regex |

## Parol siyosati

- Minimal uzunlik: 8 belgi
- Parol tasdiqlash (confirmation match)
- force_password_change: Admin majburlashi mumkin

## Kalit boshqaruvi

| Kalit | Maqsad | Hosil qilish |
|-------|--------|-------------|
| SECRET_KEY | JWT imzolash | .env (production: 32+ belgi) |
| HKDF derived keys | OTP encryption, unsubscribe tokens | `derive_key(purpose)` |
| OPENAI_API_KEY | AI xizmati | .env |
| ESKIZ_TOKEN | SMS yuborish | .env |
| TELEGRAM_BOT_TOKEN | Bot autentifikatsiya | .env |
| INTERNAL_API_TOKEN | Ichki API muloqot | .env |
| INPAY_SECRET | Webhook imzo tekshiruvi | .env |
| RESEND_API_KEY | Email yuborish | .env |

## Production xavfsizlik validatori

`config.py` dagi `ProductionSecurityValidator`:
- SECRET_KEY uzunligi ≥ 32
- HTTPS origins majburiy
- Cookie secure=True
- DB path xavfsizligi

## Xavfsizlik topilmalari va tavsiyalar

### Kuchli tomonlar
1. Argon2id — zamonaviy va xavfsiz parol hashlash
2. JWT domain-locked (iss/aud) — token boshqa domenda ishlamaydi
3. Cookie-first + httpOnly — XSS orqali token o'g'irlash qiyin
4. Magic-byte file validation — kengaytma almashtirish hujumi oldini oladi
5. CSRF middleware — cookie auth uchun CSRF himoya
6. Conditional UPDATE — race condition himoyasi
7. Production validator — konfiguratsiya xatolarini oldini oladi
8. HKDF kalit hosil qilish — har maqsad uchun alohida kalit

### Diqqatga sazovor joylar
1. **HS256 JWT**: Asimmetrik (RS256) ga o'tish ko'rib chiqilishi mumkin (kalit aylanishi osonlashadi)
2. **SQLite production**: WAL + busy_timeout yaxshi, lekin PostgreSQL tavsiya etiladi
3. **Admin IP Allowlist**: Konfiguratsiyaga bog'liq — bo'sh bo'lsa himoya yo'q
4. **Rate limiting**: memory:// production uchun mos emas — redis:// ishlatilishi kerak
5. **Internal API token**: Statik shared secret — rotatsiya mexanizmi yo'q
