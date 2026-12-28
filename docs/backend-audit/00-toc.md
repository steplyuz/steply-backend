# Steply Backend — Arxitektura auditi

## Mundarija (Table of Contents)

| # | Hujjat | Tavsif |
|---|--------|--------|
| 01 | [Loyiha tuzilishi](01-project-structure.md) | Papka tuzilishi, texnologiyalar, statistika |
| 02 | [Ilova arxitekturasi](02-application-architecture.md) | Middleware, DI, modul bog'liqliklari, arxitektura diagrammasi |
| 03 | [API endpoint'lar](03-api-endpoints.md) | Barcha ~201 endpoint katalogi, auth talablari |
| 04 | [Ma'lumotlar bazasi](04-database-analysis.md) | Jadvallar, munosabatlar, indekslar, cheklovlar |
| 05 | [Autentifikatsiya va xavfsizlik](05-auth-security.md) | JWT, Argon2id, CSRF, fayl xavfsizligi, topilmalar |
| 06 | [Biznes mantiq](06-business-logic.md) | Billing, imtihonlar, baholash, amaliyot, AI, bildirishnomalar |
| 07 | [Tashqi xizmatlar](07-external-services.md) | Integratsiyalar, background tasks, failover tahlili |
| 08 | [Ishlash va miqyoslash](08-performance.md) | DB ishlashi, async, caching, miqyoslash tahlili |
| 09 | [Testlash va kod sifati](09-testing.md) | Test infratuzilmasi, kod namunalari, xavfsizlik tekshiruvlari |
| 10 | [Yakuniy hisobot](10-final-report.md) | Barcha topilmalar, tavsiyalar, ustuvor harakat rejasi |

---

*Audit sanasi: 2026-12-29*
*Audit turi: Read-only kod tahlili (hech qanday kod o'zgartirilmagan)*
*Qamrov: ~266 Python fayl, 37 Alembic migratsiya, ~201 API endpoint, 13+ modul*
