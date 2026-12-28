# PERFORMANCE & SCALABILITY AUDIT

## Database Performance

### Engine Configuration
```python
# app/core/database.py
engine = create_async_engine(
    DATABASE_URL,
    connect_args={
        "check_same_thread": False,
        "timeout": 15,
    },
    echo=False,
)
# SQLite pragmas applied on connect:
# PRAGMA journal_mode=WAL
# PRAGMA foreign_keys=ON
# PRAGMA busy_timeout=15000
```

**WAL mode**: Allows concurrent readers + single writer; significantly better read throughput than default journal mode.
**busy_timeout=15000ms**: Write contention retried for up to 15s before `OperationalError`.

### SQLite Concurrency Limitations
- SQLite is a **file-based, single-writer** database
- Under WAL: N concurrent readers, 1 writer at a time
- FastAPI async + multiple workers → write contention on high traffic
- `SELECT...FOR UPDATE` is **silently ignored** (critical for AI quota enforcement)
- Not horizontally scalable (can't run multiple server instances writing to the same SQLite file)
- **Recommendation**: Migrate to PostgreSQL before scaling beyond a single server

---

## Query Performance Analysis

### Missing Indexes (Critical)
1. **`user_subscriptions(user_id, is_active, end_date)`**
   - Every API request that checks entitlements runs this query
   - Currently indexed only on `user_id`; full table scan for `is_active + end_date` filter
   - **Impact**: O(N) for every authenticated request to protected endpoints

2. **`ai_credit_grants(user_id, credits_remaining)`**
   - Called on every AI operation to find available credits
   - Composite index exists per audit: `(user_id, credits_remaining)` — **good**

3. **`practice_attempts(user_id, skill, created_at)`** for weekly/monthly count queries
   - Entitlement check counts attempts in the last 7/30 days
   - Without date range index, full scan of user's attempts

4. **`notification_messages(status, next_attempt_at)`**
   - Delivery worker polls this repeatedly
   - Index exists — **good**

### N+1 Query Risks
- `users` → `user_contacts` (selectin configured — **mitigated**)
- `users` → `identities` (selectin configured — **mitigated**)
- `mock_exam_attempts` → `mock_skill_attempts` (lazy by default — **potential N+1**)

### Heavy Queries
- `GET /billing/admin/reports/financial`: aggregation across all orders, no pagination
- `GET /users/admin`: user list may load all users without cursor pagination

---

## Async Architecture

### Event Loop Usage
FastAPI + SQLAlchemy async runs all I/O on a single event loop per worker process.

**Non-blocking operations**:
- All DB queries (aiosqlite)
- All HTTP client calls (httpx.AsyncClient)
- File I/O... **partially** (Python file I/O is blocking — not using `aiofiles`)

**Blocking operations (run in `asyncio.to_thread()`)**:
- `boto3` AWS Transcribe calls ✅
- `faster-whisper` local STT ✅
- `reportlab` PDF generation (assumed synchronous)
- `opencv` OMR processing (assumed synchronous)

**Potential event loop blocking**:
- File system operations during audio upload saving
- Large PDF generation without thread offload
- `pytesseract` OCR (CPU-intensive, blocks event loop if not threaded)

---

## Speaking AI Pipeline Concurrency

```python
# app/modules/tests/speaking/ai_service.py
semaphore = asyncio.Semaphore(4)

async def transcribe_with_semaphore(submission):
    async with semaphore:
        return await transcribe_audio(submission)

tasks = [transcribe_with_semaphore(s) for s in submissions]
results = await asyncio.gather(*tasks)
```

- Max 4 concurrent transcriptions per job
- With multiple simultaneous jobs: total concurrent transcriptions = 4 × active_jobs
- OpenAI API rate limits may throttle if many jobs run simultaneously

---

## HTTP Client Management

### httpx Clients
```python
# app/core/http_client.py (inferred)
# Single shared AsyncClient per service
_client: httpx.AsyncClient | None = None

async def get_client():
    global _client
    if _client is None:
        _client = httpx.AsyncClient()
    return _client
```

- Connection pooling via shared client ✅
- Risk: client not explicitly closed on shutdown (lifespan may not close all clients)

---

## File Storage Performance

- Audio files stored as local filesystem files
- Large audio files (up to 20MB) read entirely into memory for transcription
- No streaming upload to STT providers
- S3 uploads buffered in memory before sending (AWS provider)

**Recommendation**: Stream large files directly to S3; avoid loading into memory.

---

## Background Job Limitations

### Current Architecture (FastAPI BackgroundTasks)
- In-process, no persistence
- Failed jobs (server crash) are lost
- No retry mechanism
- No job scheduling
- No distributed processing

### Impact
- Speaking AI job in progress when server restarts: `status=running` forever (stuck)
- DB shows running jobs with no worker — requires manual cleanup
- No visibility into queue depth

### Recommendation
Consider ARQ (async Redis Queue) or Celery for:
- Persistent job queue
- Automatic retry on failure
- Distributed processing
- Job status visibility

---

## Memory Usage Concerns

### Large Object Allocations
1. **Audio files**: entire file loaded into memory per transcription (up to 20MB × 4 concurrent = 80MB peak)
2. **PDF generation**: reportlab builds entire document in memory
3. **OMR image processing**: opencv loads full image (possibly 10MB+)
4. **SQLAlchemy result sets**: large admin queries return all rows

### Python Memory Management
- CPython has GIL; CPU-bound tasks (image processing, OCR) hold the GIL
- Each async worker process: ~100-200MB baseline + audio overhead
- With 4 concurrent transcriptions: potential 500MB+ peak per worker

---

## Connection Pool Configuration

SQLAlchemy async engine with SQLite:
```python
# Default pool for aiosqlite: StaticPool (single connection) or NullPool
# Current config doesn't specify pool_size — uses defaults
```

SQLite with aiosqlite typically uses `AsyncAdaptedQueuePool` with default size=5, max_overflow=10.

**Risk**: Under burst load, 15 concurrent DB operations waiting on pool — busy_timeout=15s before error.

---

## Scalability Assessment

| Dimension | Current State | Limit | Notes |
|---|---|---|---|
| Concurrent reads | Good (WAL) | ~100/s | SQLite WAL handles reads well |
| Concurrent writes | Moderate | ~20/s | Single writer serialization |
| Horizontal scaling | No | 1 server | SQLite not shareable |
| Background jobs | Fragile | — | In-process, no persistence |
| Memory per worker | ~200-500MB | — | Audio processing peaks |
| File storage | Local FS | Server disk | No CDN/S3 for user files |

---

## Performance Recommendations

### Critical (address before scaling)
1. Add `(user_id, is_active, end_date)` index on `user_subscriptions`
2. Migrate from SQLite to PostgreSQL for multi-instance and `SELECT FOR UPDATE`
3. Add persistent job queue (ARQ/Celery) for Speaking AI jobs

### High Priority
4. Stream audio files to STT providers instead of loading into memory
5. Add cursor-based pagination to admin list endpoints
6. Use `aiofiles` for audio file I/O in background tasks

### Medium Priority
7. Add Redis caching for subscription entitlement checks (high read volume)
8. Add compound index on `practice_attempts(user_id, skill, created_at)`
9. Move file storage to S3-compatible object storage
10. Add APM (Sentry Performance / Datadog) to identify slow queries in production
