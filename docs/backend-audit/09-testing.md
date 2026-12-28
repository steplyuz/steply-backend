# 09 — Testlash va kod sifati (Testing & Code Quality)

## Test infratuzilmasi

### Test fayllari

~50 test fayl `tests/` papkasida.

### Test frameworki

- **pytest** — asosiy test runner
- **pytest-asyncio** — asinxron testlar
- **httpx** — TestClient (FastAPI)
- **SQLAlchemy** — test DB (SQLite in-memory yoki fayl)

### Test turlari (kuzatilgan)

| Tur | Mavjud? | Izoh |
|-----|---------|------|
| Unit tests | ✓ | Service qatlami |
| Integration tests | ✓ | API endpoint + DB |
| E2E tests | △ | Qisman (API orqali) |
| Performance tests | ✗ | Mavjud emas |
| Security tests | ✗ | Mavjud emas (manual audit) |

## Kod sifati namunalari

### Kuchli tomonlar

1. **Izchil arxitektura**: Har modul models → schemas → service → router

2. **Type hints**: Pydantic schemas + SQLAlchemy models + function signatures

3. **Error handling**:
   ```python
   # Markaziy xato formati
   class AppError(HTTPException):
       code: str  # Barqaror API kontrakt
   
   # make_code() — route name + status code
   # Masalan: "auth.login.401"
   ```

4. **Input validation**: Pydantic v2 schemas with custom validators
   ```python
   # Telefon validatsiya: +998XXXXXXXXX
   # Username: alphanumeric + underscore, lowercase
   # Password: min 8 chars + confirmation
   ```

5. **IDOR himoyasi**: User ID filter barcha so'rovlarda
   ```python
   # Namuna (reading services):
   MockSkillAttempt.user_id == user_id  # client-supplied ID filter
   ```

6. **Race condition himoyasi**: 
   ```python
   # Conditional UPDATE (SQLite-safe)
   UPDATE ... WHERE status = 'expected' AND ...
   
   # Active scope key (practice)
   active_scope_key UNIQUE constraint
   
   # Atomic seat reservation
   UPDATE ... WHERE seats_taken < capacity
   ```

7. **Untrusted data handling**:
   ```python
   # AI grading: random boundary tags
   sanitize_untrusted_text(text, limit)
   # HTML escaping for email variables
   _html.escape(str(v), quote=True)
   ```

8. **Idempotent operatsiyalar**:
   - Notification: idempotency_key
   - inPAY webhook: webhook_id
   - Promo: per-user UNIQUE usage
   - Subscription notifications: ref-based dedup

### Yaxshilanish joylari

1. **Test coverage**: ~50 test fayl ~266 Python fayl uchun — coverage past bo'lishi mumkin

2. **Docstring consistency**: Ko'p servislar o'zbek tilida commented, lekin standart yo'q

3. **Router hajmi**: `billing/router.py` 960+ qator — kichikroq fayllarga bo'linishi mumkin

4. **Service facade**: `WritingService` — yaxshi facade namunasi, boshqa modullar ham shunday qilinishi mumkin

5. **Configuration validation**: Production validator mavjud, lekin barcha muhit o'zgaruvchilarini qamramaydi

## Kod tuzilishi namunalari

### Model namunasi (yaxshi)

```python
# UUID PK, enum fields, relationships, timestamps
class User(Base):
    id = Column(UUID, primary_key=True, default=uuid4)
    global_role = Column(Enum(GlobalRole))
    created_at = Column(DateTime, default=utcnow)
    # Relationships: profile, contacts, sessions, identities
```

### Service namunasi (yaxshi)

```python
class ReadingService(PaperVersionedExamMixin):
    PAPER_MODULE = PaperModule.READING
    MODULE_LABEL = "READING"
    # Mixin: paper/answer-key/answer-sheet (DRY)
    
    async def create_test(self, data):
        # Validation → ID generation → DB write → commit
    
    async def submit_answers(self, user_id, test_id, data):
        # Auth check → answer resolution → scoring → result
```

### Error handling namunasi (yaxshi)

```python
# Notification: asosiy oqim hech qachon buzilmaydi
async def emit_event(db, event_code, *, user_id, ref, variables):
    # ... exception'lar tutiladi, faqat log yoziladi
    except Exception as exc:  # asosiy jarayon buzilmasin
        logger.info("notification o'tkazib yuborildi: %s", detail)
```

### Scoring namunasi (yaxshi)

```python
# Yagona manba: scoring_policy.py
# Barcha baholash formulalari BIR JOYDA
scale_listening_reading(raw, total=35) → (score, cefr)
writing_speaking_final(raw) → final_score
speaking_final(raw) → final_score
overall_cefr(sections) → (average, cefr)
rasch_theta_mle(...) → theta  # Kelgusi Rasch modeli uchun tayyor
```

## Linting va formatting

| Vosita | Mavjud? | Izoh |
|--------|---------|------|
| Black/ruff format | Kuzatilmagan | Formatlash tartibi noma'lum |
| isort | Kuzatilmagan | Import tartibi aralash |
| mypy | Kuzatilmagan | Type checking |
| noqa comments | ✓ | `# noqa: BLE001`, `# noqa: E712` |

## Xavfsizlik tekshiruvlari (kodda)

| Tekshiruv | Qo'llaniladi |
|-----------|-------------|
| Path traversal | `private_path()` → resolve() + parent check |
| SQL injection | SQLAlchemy ORM (parametrli querylar) |
| XSS (server) | HTML escape (email variables) |
| IDOR | user_id filter barcha so'rovlarda |
| CSRF | Middleware (cookie auth uchun) |
| File upload | Magic bytes + size limit + server-generated names |
| Rate limiting | slowapi (IP-based) |
| Timing attack | Argon2id (constant-time) |

## Tavsiyalar

1. **Test coverage oshirish**: Muhim biznes mantiq (billing, scoring, auth) uchun testlar qo'shish
2. **CI/CD pipeline**: Avtomatik test, lint, type check
3. **Ruff/Black**: Kod formatlash standarti
4. **mypy**: Static type checking
5. **Security testing**: OWASP test suite
6. **Load testing**: k6/locust bilan ishlash testlari
7. **API documentation**: OpenAPI spec validatsiya va versiyalash
