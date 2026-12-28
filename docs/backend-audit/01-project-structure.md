# 01 — Loyiha tuzilishi (Project Structure)

## Umumiy ko'rinish

Steply backend — O'zbekiston bozori uchun ko'p darajali CEFR imtihoniga tayyorgarlik platformasi. FastAPI + SQLAlchemy (async) + Alembic yordamida qurilgan monolitik, modulli arxitektura.

## Statistika

| Metrika | Qiymat |
|---------|--------|
| Python fayllari | ~266 |
| API endpoint'lar | ~201 |
| Alembic migratsiyalar | 37 |
| Test fayllari | ~50 |
| Model fayllari | 13 modul |
| requirements.txt qatorlari | 63 |

## Papka tuzilishi

```
steply-backend/
├── app/
│   ├── main.py                    # FastAPI ilova, middleware, routers
│   ├── core/                      # Infratuzilma
│   │   ├── config.py              # Pydantic Settings (70+ o'zgaruvchi)
│   │   ├── database.py            # AsyncSession, SQLite pragmas
│   │   ├── security.py            # JWT (HS256) + Argon2id
│   │   ├── errors.py              # AppError, make_code()
│   │   ├── rate_limit.py          # slowapi Limiter
│   │   ├── file_storage.py        # Private local fayl saqlash
│   │   ├── keys.py                # HKDF kalit hosil qilish
│   │   ├── paths.py               # PRIVATE_DIR, STATIC_DIR
│   │   ├── clock.py               # utcnow() yordamchi
│   │   ├── id_generator.py        # Test/exam IDlari
│   │   ├── media.py               # Rasm o'lchamini o'zgartirish
│   │   └── models_registry.py     # Barcha modellarni import qilish
│   │
│   └── modules/                   # Biznes modullari
│       ├── auth/                  # Autentifikatsiya va sessiyalar
│       │   ├── models.py          # User, UserProfile, UserContact, UserSession, Identity, VerificationCode
│       │   ├── dependencies.py    # get_current_user, require_role
│       │   ├── service.py         # Login, register, password, OTP
│       │   ├── sms.py             # Eskiz SMS integratsiya
│       │   ├── telegram_oidc.py   # Telegram Authorization Code + PKCE
│       │   └── router.py          # /auth/* endpointlari
│       │
│       ├── users/                 # Profil va kontaktlar
│       │   ├── service.py         # Avatar, kontakt, sessiya boshqaruvi
│       │   ├── schemas.py         # Telefon/username validatsiya
│       │   └── router.py
│       │
│       ├── billing/               # Obuna, to'lov, kvotalar
│       │   ├── models.py          # 15+ jadval: SubscriptionPlan, BillingOrder, PromoCode, AIUsage...
│       │   ├── entitlements.py    # Tier/kvota/skill tekshiruvi
│       │   ├── tier_config.py     # Admin-managed tier konfiguratsiyasi
│       │   ├── router.py          # 960+ qator, barcha billing API
│       │   ├── inpay.py           # inPAY to'lov integratsiya
│       │   ├── review.py          # Buyurtma tasdiqlash/rad etish
│       │   ├── promo.py           # Promo kodlar
│       │   └── subscription_notifications.py  # Obuna eslatmalari
│       │
│       ├── tests/                 # IELTS ko'nikmalar
│       │   ├── reading/           # Reading CRUD, submit, scoring
│       │   ├── listening/         # Listening CRUD, audio, submit
│       │   ├── writing/           # Writing facade, AI grader, scoring
│       │   ├── speaking/          # Speaking test, audio recording, AI
│       │   ├── attempts/          # Umumiy urinish infratuzilmasi
│       │   ├── scoring_policy.py  # Rasmiy baholash jadvallari
│       │   ├── content_access.py  # Kontent ruxsati
│       │   └── overall/           # Umumiy natija
│       │
│       ├── exams/                 # Imtihon tizimi
│       │   ├── mock/              # Mock exam: sessiya, ro'yxatdan o'tish, o'rindiq, finalizatsiya
│       │   ├── paper/             # Qog'oz imtihon: PDF, versiyalash, OMR
│       │   └── auth/              # Imtihon autentifikatsiyasi
│       │
│       ├── practice/              # Practice urinishlari
│       │   └── service.py         # start, save, finalize, state
│       │
│       ├── admin/                 # Admin panel
│       │   ├── service.py         # Statistika, Excel eksport
│       │   ├── stats_service.py   # Faollik statistikasi
│       │   ├── system_settings.py # DB-asosli tizim sozlamalari
│       │   └── fastadmin.py       # FastAdmin konfiguratsiyasi
│       │
│       ├── notifications/         # Xabarlar tizimi
│       │   ├── service.py         # Shablon, navbat, yuborish, broadcast
│       │   ├── channels.py        # SMS, Telegram, Email provayderlar
│       │   ├── gmail.py           # Gmail OAuth integratsiya
│       │   └── email_layout.py    # HTML email shablon
│       │
│       ├── activity/              # Foydalanuvchi faolligi
│       │   └── service.py         # Heartbeat, kunlik faollik
│       │
│       ├── onboarding/            # Foydalanuvchi onboarding
│       │   └── service.py         # AI reja generatsiyasi
│       │
│       ├── referral/              # Referal tizimi
│       │   └── service.py         # Kod, bog'lash, mukofot, kreditlar
│       │
│       └── analysis/              # Tahlil moduli
│           └── router.py          # Video/audio tahlil
│
├── bot.py                         # Telegram registration bot (aiogram)
├── scripts/
│   └── process_notifications.py   # Notification worker (alohida jarayon)
├── migrations/
│   └── versions/                  # 37 Alembic migratsiya
├── tests/                         # ~50 test fayl
├── requirements.txt               # 63 paket
├── .env.example                   # 180 qator, 18 bo'lim
└── CLAUDE.md                      # Claude Code konfiguratsiya
```

## Asosiy texnologiyalar

| Toifa | Texnologiya | Versiya |
|-------|-------------|---------|
| Framework | FastAPI | 0.128.0 |
| ASGI | Uvicorn | 0.40.0 |
| ORM | SQLAlchemy (async) | 2.0.45 |
| DB (dev) | SQLite + aiosqlite | WAL mode |
| DB (prod) | PostgreSQL + asyncpg | — |
| Migratsiya | Alembic | — |
| Auth | PyJWT (HS256) + Argon2id | — |
| AI | OpenAI API | — |
| STT | faster-whisper / AWS Transcribe | — |
| Bot | aiogram | — |
| Email | Resend API + Gmail OAuth | — |
| SMS | Eskiz API | — |
| PDF | reportlab | — |
| OMR | OpenCV + Tesseract | — |
| Rate limit | slowapi | — |
| File gen | Pillow, openpyxl, qrcode | — |
| Storage | Local filesystem + S3 (audio) | — |

## Muhim konfiguratsiya fayllari

- **app/core/config.py** — 70+ .env o'zgaruvchilari, production validator
- **.env.example** — Barcha muhit o'zgaruvchilarining to'liq ro'yxati
- **requirements.txt** — Barcha Python paketlari
- **migrations/** — 37 Alembic migratsiya versiyasi
