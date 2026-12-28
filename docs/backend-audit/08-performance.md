# 08 — Ishlash va masshtablanish (Performance & Scalability)

## Ma'lumotlar bazasi ishlashi

### SQLite (dev/test)

| Sozlama | Qiymat | Maqsad |
|---------|--------|--------|
| journal_mode | WAL | Parallel o'qish, serializatsiyalangan yozish |
| busy_timeout | 15000ms | Yozish ziddiyatlarida kutish |
| foreign_keys | ON | Ma'lumotlar muvofiqligi |

**Cheklashlar**: SQLite WAL rejimi yagona yozuvchi modelini qo'llaydi. Yuqori yozish yuklamasi uchun PostgreSQL tavsiya etiladi.

### PostgreSQL (prod)

asyncpg driver — asinxron ulanish pool. Konfiguratsiya `DATABASE_URL` orqali.

### Query namunalari

#### Eager loading (N+1 oldini olish)

```python
# Yaxshi: selectinload orqali
select(ReadingTest).options(
    selectinload(ReadingTest.parts)
    .selectinload(ReadingPart.questions)
    .selectinload(ReadingQuestion.options)
)

# Yaxshi: SpeakingTest uchun
select(SpeakingTest).options(
    selectinload(SpeakingTest.part_1_1),
    selectinload(SpeakingTest.part_1_2),
    selectinload(SpeakingTest.part_2),
    selectinload(SpeakingTest.part_3),
)
```

**Izoh**: Async SQLAlchemy'da lazy loading `MissingGreenlet` xatosini keltirib chiqaradi, shuning uchun `selectinload` izchil ishlatilgan.

#### Atomic operatsiyalar

```python
# Seat reservation (race-safe)
UPDATE mock_exam_sessions SET seats_taken = seats_taken + 1
WHERE id = ? AND seats_taken < capacity

# Order approval (double-claim prevention)
UPDATE billing_orders SET status = 'PAID', reviewed_by = ?
WHERE id = ? AND status = 'UNDER_REVIEW'

# Notification processing (parallel-safe)
SELECT ... FROM notification_messages
WHERE status = 'QUEUED' AND next_attempt_at <= now
WITH FOR UPDATE SKIP LOCKED
```

### Potensial N+1 joylari

1. **Admin stats**: `stats_service.py` — bir nechta `SELECT COUNT(*)` ketma-ket (har bir skill uchun). Bitta so'rov bilan optimallashtirilishi mumkin.
2. **Broadcast**: `notification/service.py` — `_eligible_user_ids()` har batch + har kanal uchun alohida query. Katta foydalanuvchi bazasida sezilarli bo'lishi mumkin.
3. **User list (admin)**: Profil + kontaktlar alohida querylar.

## Asinxron arxitektura

### Event loop foydalanish

| Operatsiya | Usul | Fayl |
|------------|------|------|
| DB queries | AsyncSession (native async) | Barcha servislar |
| File I/O | `asyncio.to_thread()` | speaking/services.py, transcription.py |
| HTTP calls | httpx.AsyncClient | bot.py, inpay.py |
| OpenAI API | AsyncOpenAI | ai_grader.py, ai_service.py |
| Whisper (local) | `asyncio.to_thread()` + thread lock | transcription.py |
| AWS Transcribe | `asyncio.to_thread()` (blocking boto3) | transcription.py |
| ffmpeg | `asyncio.create_subprocess_exec()` | speaking/services.py |
| ffprobe | `asyncio.create_subprocess_exec()` | speaking/services.py |

### Concurrency control

| Mexanizm | Qo'llanilish | Fayl |
|----------|-------------|------|
| `asyncio.Semaphore(4)` | Speaking transcription parallelism | ai_service.py |
| `threading.Lock()` | Local Whisper model | transcription.py |
| `with_for_update(skip_locked=True)` | Notification processing | service.py |
| Conditional UPDATE | Order/submission claim | review.py, services.py |
| `active_scope_key` UNIQUE | Practice attempt dedup | practice/service.py |

## Background Tasks

### FastAPI BackgroundTasks

```python
# Speaking AI job
BackgroundTasks.add_task(run_job, job_id)
  → Alohida DB sessiya (AsyncSessionLocal)
  → Request sessiyasiga bog'liq emas
  → Xato → kredit qaytarish + job status=failed
```

### Worker jarayoni

```
process_notifications.py:
  → Alohida systemd servis
  → Doimiy loop: scan → process → sleep
  → Subscription check: har 15 daqiqada
  → Batch: 50 xabar (konfiguratsiya mumkin)
```

## Caching

### Hozirgi holat

| Qatlam | Cache | Izoh |
|--------|-------|------|
| System settings | Yo'q (har o'qishda DB) | Ataylab: instant propagation |
| Rate limiting | memory:// (dev) / redis:// (prod) | slowapi |
| Whisper model | Singleton (lazy load) | Thread-safe |
| OpenAI client | Module-level instance | Reuse connection |
| Bot settings | `@lru_cache(maxsize=1)` | Process lifetime |

### Tavsiyalar

1. **SystemSetting cache**: Tez-tez o'qiladigan sozlamalar (masalan SMS toggle) uchun qisqa TTL cache
2. **Tier configuration cache**: `TierSkillAccess`, `TierPracticeLimit` kamdan-kam o'zgaradi — cache samarali bo'ladi
3. **User entitlements cache**: Har so'rovda tier aniqlash DB-intensive — qisqa cache (30-60s)

## Fayl saqlash

### Hajm limitleri

| Fayl turi | Limit | Validatsiya |
|-----------|-------|------------|
| Avatar | 5 MB | Magic bytes (JPG/PNG/WebP) |
| Listening audio | 100 MB | Chunk-based writing, magic bytes |
| Speaking audio | `SPEAKING_MAX_AUDIO_MB` | Magic bytes, duration check |
| Receipt | Configurable | Magic bytes |
| STT input | 24 MB (OpenAI limit) | Size check |

### Audio processing

```
Speaking recording:
  1. Chunk upload: 1MB chunklar (stream, xotiraga to'liq o'qilmaydi)
  2. Draft: chunk_urls[] tracking, total_bytes monitoring
  3. Finalize: segments detection → ffmpeg merge (multi-session) / byte concat (single)
  4. Duration: ffprobe (server) / client-reported (fallback)
  5. Cleanup: chunks → delete after finalize

Listening audio:
  1. Upload: chunk-based writing (1MB chunks)
  2. Magic bytes validation
  3. Private storage
```

## Masshtablanish choralari

### Horizontal scaling tayyor

| Komponent | Tayyor? | Izoh |
|-----------|---------|------|
| API server | ✓ | Stateless (session DB'da) |
| DB | △ | SQLite → PostgreSQL kerak |
| File storage | △ | Local → S3/shared volume kerak |
| Rate limiting | △ | memory:// → redis:// kerak |
| Background tasks | △ | In-process → task queue kerak |
| Notification worker | ✓ | SKIP LOCKED — parallel-safe |
| Bot | ✗ | Bitta nusxa (Telegram constraint) |

### Bottleneck tahlili

1. **SQLite yozish**: Yagona yozuvchi — yuqori yozish yuklamasi uchun PostgreSQL
2. **Local file storage**: Bitta server — S3/shared volume kerak
3. **In-process background tasks**: Worker o'lsa task yo'qoladi — Celery/arq
4. **OpenAI API latency**: 15-60s timeout — user UX ta'sir qiladi
5. **ffmpeg processing**: CPU-intensive — alohida worker pool tavsiya
6. **Broadcast**: 500 batch — katta foydalanuvchi bazasida sekin

### Tavsiyalar

1. **PostgreSQL migrasiya**: Production uchun birinchi qadam
2. **Redis cache**: Rate limiting + session cache + pub/sub
3. **S3 file storage**: Barcha audio/image fayllar uchun
4. **Task queue**: Celery/arq — AI grading, notification, PDF
5. **Connection pooling**: asyncpg pool size tuning
6. **CDN**: Statik fayllar va public media uchun
