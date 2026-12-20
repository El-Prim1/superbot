# Handoff: SuperBot Development — Stage 1, Step 3 (PostgreSQL Repositories)

**Пометка:** файл создан в новой сессии. Реализация 28 репозиториев ЕЩЁ НЕ НАЧАТА. First step: изучить handoff и составить план первого шага.

---

## 1. Назначение проекта, архитектура и утверждённые технические решения

**SuperBot** — единое Telegram-приложение на aiogram 3, объединяющее два независимых функциональных направления: Mafia Assistant (игры мафия) и ZovBot (управление группами, созыв, mute, уведомления). Оба модуля работают через одного бота и один токен, но сохраняют независимую бизнес-логику, настройки и интерфейсы.

### Утверждённые технические решения (из `.kilo/plans/1797431596537-technical-specification.md`)

- Python 3.11+, aiogram==3.30.0 (единственный Telegram-фреймворк, pyTelegramBotAPI не используется).
- Supabase PostgreSQL — единственное постоянное хранилище; доступ через asyncpg==0.32.0.
- APScheduler (`AsyncIOScheduler`) — фоновые задачи (еженедельные напоминания, глобальный mute, снятие закреплений, ежедневная очистка).
- `aiogram.fsm.storage.memory.MemoryStorage` — временное FSM (TTL 24 ч).
- aiohttp — HTTP health endpoint (`GET /health` → `"OK"`).
- Hosting: Render (long polling в одном процессе с polling + scheduler + HTTP).
- CI: GitHub Actions (ubuntu-latest, Python 3.11).
- Переменные окружения: `BOT_TOKEN`, `DATABASE_URL`, `SCHEDULER_TIMEZONE` (дефолт `UTC`), `PORT` (дефолт `8080`). `.env` не коммитится; `.env.example` — только названия переменных.
- Telegram ID хранятся в `BIGINT`.
- Перенос данных из SQLite `users.db` ZovBot не требуется (создаётся с нуля).
- Merge-логику `migrate_chat_id` и `remove_chat` не менять.
- Не изменять бизнес-логику, интерфейсы и тексты без согласования.
- Коммиты только по согласованию с владельцем проекта.

### Архитектура (слои)

- `domain/` — бизнес-логика без зависимости от Telegram API и БД.
- `handlers/` — Telegram-обработчики и Router (подпапки `mafia/`, `group/`).
- `infrastructure/db/` — PostgreSQL, пул, репозитории, миграции.
- `infrastructure/telegram/` — адаптер Telegram API.
- `infrastructure/scheduler/` — фоновые задачи.
- `core/` — конфигурация, логирование, клавиатуры, утилиты, single-screen навигация.
- `workers/` — запуск/остановка APScheduler и фоновых задач.
- `tests/unit/`, `tests/integration/`, `tests/handlers/`.

### Политика хранения данных

- Группа удаляется через 30 дней после отключения бота; настройки восстанавливаются при возврате.
- Персональные настройки удаляются через 15 дней после блокировки пользователя.
- Очистка через APScheduler раз в сутки, идемпотентная, транзакционная, с логированием.

---

## 2. Структура проекта и стек

### Корень репозитория: `C:\Users\Emmanuil\Documents\superbot`

```
main.py                    # точка входа (HTTP сервер + aiogram polling)
config/settings.py         # BOT_TOKEN, DATABASE_URL, SCHEDULER_TIMEZONE, PORT
core/logging.py            # setup_logging()
core/text_utils.py         # санитизация текста
core/keyboards.py          # общие клавиатуры
core/ui/single_screen.py   # single-screen навигация (Mafia Assistant)
core/ui/navigation.py      # навигация
infrastructure/db/__init__.py
infrastructure/db/pool.py  # create_pool(dsn), close_pool(pool) — asyncpg
infrastructure/db/migrate.py  # run_migrations(pool), advisory lock, per-migration transaction
infrastructure/db/migrations/001_initial.sql  # DDL: groups + 7 ZovBot таблицы + schema_migrations
infrastructure/db/repositories.py  # ТРЕБУЕТСЯ СОЗДАТЬ — 28 методов (Stage 1, Step 3)
handlers/__init__.py
handlers/main_router.py    # включение роутеров mafia/ и group/
handlers/mafia/__init__.py
handlers/group/__init__.py
tests/conftest.py          # os.environ.setdefault("BOT_TOKEN", "123456789:TEST_TOKEN_12345")
tests/__init__.py
tests/unit/test_health.py
tests/unit/test_shutdown.py
tests/unit/test_smoke.py
tests/integration/__init__.py
tests/integration/test_schema.py  # pg_pool, clean_db, _verify_test_db, 12 тестов (schema + миграции + защита БД)
.env                       # локально, не коммитится
.env.example               # названия переменных без секретов
requirements.txt           # aiogram==3.30.0, aiohttp==3.14.3, python-dotenv, asyncpg==0.32.0, pytest>=8.0, pytest-asyncio>=0.24
pytest.ini                 # asyncio_mode = auto, asyncio_default_fixture_loop_scope = function
.github/workflows/ci.yml   # job "unit" (pytest tests/unit), job "integration" (postgres:15 service, SUPABASE_TEST_DSN=.../supertest)
.gitignore
```

### Стек (requirements.txt)

```
aiogram==3.30.0
aiohttp==3.14.3
python-dotenv==1.2.2
asyncpg==0.32.0
pytest>=8.0
pytest-asyncio>=0.24
```

---

## 3. Полный план этапов разработки (из техспецификации)

| Этап | Название | Статус |
|------|----------|--------|
| 0 | Минимальный каркас SuperBot (точка входа, aiogram, health endpoint, polling, базовые тесты, CI) | **Завершён** |
| 1 | PostgreSQL и базовая инфраструктура (пул, схема, миграции, репозитории, интеграционные тесты) | **В 진행е — Step 3 не начат** |
| 2 | Перенос ZovBot (обработчики, convene, mute, notify, настройки, личное меню) | Не begun |
| 3 | Перенос Mafia Assistant (Reveal, Advocate, Lists, FSM, single-screen UI) | Не begun |
| 4 | Общие настройки и интерфейс (два раздела личного меню, модель групп) | Не begun |
| 5 | Планировщик и политика хранения (30/15 дней, очистка, восстановление задач) | Не begun |
| 6 | Финальное тестирование, Docker, Render, Supabase, README | Не begun |

**Ограничение:** не выполнять несколько крупных этапов одновременно; каждый этап — тесты и проверяемый результат.

---

## 4. Завершённые этапы Stage 0 и Stage 1

### Stage 0 — завершён

Коммиты (история `git log --oneline`):

```
be0d0f1 feat: Add tests for database protection and SUPABASE_TEST_DSN environment variable requirement
2d88340 fix: Ensure SUPABASE_TEST_DSN is required for integration tests and improve database cleanup checks
18c26c2 fix: Update database name in CI configuration and tests for consistency
d4917ca feat: Implement database migration system with initial schema and integration tests
2544c64 feat: Add database connection pool implementation and initialize infrastructure modules
b085749 feat: Update health check endpoint and add unit tests for graceful shutdown
6276184 chore: Remove ZovBot and Mafia Assistant Bot submodules
544a684 feat: Initialize SuperBot project structure with environment configuration, CI setup, and core components
7c0170d Add exploration plan for Mafia Assistant Bot
83469b1 initial commit
```

Working tree чистый (`git status` — без изменений).

Реализовано в Stage 0:
- `main.py` — HTTP сервер `aiohttp` на `0.0.0.0:PORT`, `GET /health` → `"OK"`; `Bot(token=BOT_TOKEN)`, `Dispatcher()`; `delete_webhook()`; `try/finally` с `bot.session.close()` + `runner.cleanup()`.
- `config/settings.py` — `BOT_TOKEN`, `DATABASE_URL`, `SCHEDULER_TIMEZONE`, `PORT` через `os.getenv`.
- `core/logging.py`, `core/text_utils.py`, `core/keyboards.py`, `core/ui/` — базовая инфраструктура.
- `handlers/main_router.py` — роутер (включает mafia/ и group/).
- Unit-тесты: `tests/unit/test_health.py`, `tests/unit/test_shutdown.py`, `tests/unit/test_smoke.py` — 3 теста пройдены (пул execution до создания файла handoff).
- CI: `.github/workflows/ci.yml` — job "unit" (`pytest tests/unit -q`), job "integration" (сервис `postgres:15`, БД `supertest`, `SUPABASE_TEST_DSN=postgresql://postgres:postgres@localhost:5432/supertest`, `pytest tests/integration -q`).
- `tests/conftest.py` — формат-валидный тестовый `BOT_TOKEN`.

### Stage 1, Steps 1–2 — завершён (база данных и миграции)

- `infrastructure/db/pool.py` — `create_pool(dsn)` (`min_size=1`, `max_size=10`), `close_pool(pool)` (`await pool.close()`, idempotent).
- `infrastructure/db/migrate.py` — `_ensure_schema_migrations_table()`, `_applied_versions()`, `_list_migration_files()`, `run_migrations(pool)` (per-migration transaction, advisory lock `pg_advisory_xact_lock(421112345)`, repeated execution no-op, failed migration not recorded).
- `infrastructure/db/migrations/001_initial.sql` — DDL: `groups` + 7 ZovBot таблиц (`users`, `global_mutes`, `global_mute_chat_exceptions`, `dm_users`, `convene_cooldown`, `convene_state`, `global_mute_pins`) + `schema_migrations` + `idx_users_chat_id`.
- `tests/integration/test_schema.py` — 12 тестов: `pg_pool` fixture, `clean_db` fixture, `_drop_all_tables_if_test_db` с проверкой `current_database() == 'supertest'`, `test_missing_supabase_test_dsn`, `TestSchemaCreation`, `TestMigrations`, `TestConcurrency`, `TestDbProtection`. Интеграционные тесты требуют `SUPABASE_TEST_DSN`; не запускались без PostgreSQL.

**Результат тестов не подтверждён для интеграционных тестов** (нет живого PostgreSQL в текущей среде).

---

## 5. Текущее состояние Stage 1, Step 3 — PostgreSQL Repositories

**Не начато.** Файл `infrastructure/db/repositories.py` не существует. Необходимо создать с 28 async-функциями, каждая принимает `pool: asyncpg.Pool` как первый явный аргумент (пул не хранится в `core.config`). Жизненный цикл пула принадлежит `main.py`.

Источник поведения: `ZovBot/zovbot/database/repositories.py` (28 `def` утверждено). Исходная СУБД — SQLite (`sqlite3.connect` с дефолтным `isolation_level=""`, `with get_connection()` → одна неявная транзакция на весь блок, `rollback` при исключении). PostgreSQL-реализация должна эмулировать атомарность через `async with conn.transaction():`.

### Ключевые решения переноса (утверждены в подготовке Step 3)

1. **BOOLEAN-параметры:** asyncpg не гарантирует неявное `int → BOOLEAN`. Использовать Python `bool` (`True`/`False`) для `dm_users.dm_enabled`, `convene_state.active`, `convene_state.stopped`. В `add_dm_user` — литерал `TRUE` вместо `1`. В `set_convene_state` / `update_convene_state` — `bool(active)`, `bool(stopped)` вместо `int(active)`, `int(stopped)`.

2. **`migrate_chat_id`:** 8 SQL-операций в одной транзакции (`async with conn.transaction():`):
   - `users`: `INSERT ... SELECT ... ON CONFLICT(chat_id, user_id) DO UPDATE SET` — подробная семантика см. раздел 6.
   - `DELETE FROM users WHERE chat_id = ?` (старые строки).
   - `convene_cooldown`: `ON CONFLICT(chat_id) DO UPDATE SET last_convene_at = GREATEST(convene_cooldown.last_convene_at, EXCLUDED.last_convene_at)` (не прямое присваивание — отличие от `set_convene_cooldown`).
   - `DELETE FROM convene_cooldown WHERE chat_id = ?`.
   - `convene_state`: `ON CONFLICT(chat_id) DO UPDATE SET active = MAX(...), stopped = MAX(...)`, `started_at = CASE WHEN convene_state.active THEN convene_state.started_at ELSE EXCLUDED.started_at END`.
   - `DELETE FROM convene_state WHERE chat_id = ?`.
   - `global_mute_chat_exceptions`: `INSERT OR IGNORE ... SELECT` → `INSERT ... SELECT ... ON CONFLICT (user_id, chat_id) DO NOTHING`.
   - `DELETE FROM global_mute_chat_exceptions WHERE chat_id = ?`.
   - Ранний возврат если `old_chat_id == new_chat_id`.

3. **Атомарность:** все многотабличные операции (`migrate_chat_id` — 8 операций, `set_global_mute` — 2, `clear_global_mute` — 2, `remove_chat` — 4) оборачиваются в `async with conn.transaction():`.

4. **Схема:** `001_initial.sql` не модифицировать. `users.first_name` — `TEXT NOT NULL` в SQLite и PostgreSQL (совпадение). Пользовательские ID — `BIGINT`.

---

## 6. Все 28 методов ZovBot repositories и правила переноса SQLite → PostgreSQL

### Инвентарь (каждый метод ровно один раз)

**Users (8):** `add_or_update_user`, `remove_user`, `remove_chat`, `get_users_for_chat`, `get_user_chats`, `get_user_count`, `set_user_mode`, `get_user_mode`.

**Global mutes and pins (9):** `set_global_mute`, `get_global_mute`, `clear_global_mute`, `clear_global_mute_for_chat`, `is_global_mute_cleared_for_chat`, `set_global_mute_pin`, `get_global_mute_pin`, `get_pending_global_mute_pins`, `delete_global_mute_pin`.

**DM users (2):** `add_dm_user`, `get_dm_user_ids`.

**Convene (5):** `get_convene_cooldown`, `set_convene_cooldown`, `get_convene_state`, `set_convene_state`, `update_convene_state`.

**Regular mute operations (3):** `set_mute`, `get_mute`, `clear_mute`.

**Chat migration (1):** `migrate_chat_id`.

**Итого: 28.**

### Семантика SQL по каждому методу (кратко; подробно в подготовке Step 3)

| Метод | Ключевые правила |
|-------|------------------|
| `add_or_update_user` | Upsert по `(chat_id, user_id)`; `mode` по умолчанию `'both'`; `last_seen = now`; `muted_until = 0`; `username` может быть `None`; `first_name NOT NULL`; CHECK `mode IN ('both','dm_only','chat_only')`. |
| `remove_user` | `DELETE FROM users WHERE chat_id = ? AND user_id = ?`; no-op если нет строки. |
| `remove_chat` | 4 `DELETE`: `users`, `convene_cooldown`, `convene_state`, `global_mute_chat_exceptions` по `chat_id`; атомарно. |
| `get_users_for_chat` | `SELECT ... WHERE chat_id = ? ORDER BY last_seen ASC, user_id ASC`; `[]` если пусто. |
| `get_user_chats` | `SELECT chat_id, mode, muted_until WHERE user_id = ? ORDER BY chat_id ASC`; `[]` если пусто. |
| `get_user_count` | `SELECT COUNT(*) FROM users WHERE chat_id = ?`; `0` если пусто. |
| `set_user_mode` | `UPDATE users SET mode = ? WHERE chat_id = ? AND user_id = ?`; CHECK ограничение; no-op если нет строки. |
| `get_user_mode` | `SELECT mode ...`; `"both"` если нет строки. |
| `set_mute` | `UPDATE users SET muted_until = ? WHERE chat_id = ? AND user_id = ?`; no-op если нет строки. |
| `get_mute` | `SELECT muted_until ...`; `0` если нет строки. |
| `clear_mute` | Делегация `set_mute(chat_id, user_id, 0)`. |
| `set_global_mute` | Upsert `global_mutes(user_id)` + `DELETE FROM global_mute_chat_exceptions WHERE user_id = ?`; атомарно. |
| `get_global_mute` | `SELECT muted_until ...`; `0` если нет. |
| `clear_global_mute` | `DELETE FROM global_mutes WHERE user_id = ?` + `DELETE FROM global_mute_chat_exceptions WHERE user_id = ?`; атомарно. |
| `clear_global_mute_for_chat` | `INSERT ... ON CONFLICT (user_id, chat_id) DO NOTHING`. |
| `is_global_mute_cleared_for_chat` | `SELECT 1 ...`; `True`/`False`. |
| `set_global_mute_pin` | Upsert `global_mute_pins(user_id)` обновляя `chat_id, message_id, muted_until`. |
| `get_global_mute_pin` | `SELECT chat_id, message_id, muted_until ...`; `dict` или `None`. |
| `get_pending_global_mute_pins` | `SELECT ... FROM global_mute_pins`; `[]` если пусто. |
| `delete_global_mute_pin` | `DELETE FROM global_mute_pins WHERE user_id = ?`; no-op если нет. |
| `add_dm_user` | `INSERT INTO dm_users (user_id, dm_enabled) VALUES ($1, TRUE) ON CONFLICT(user_id) DO UPDATE SET dm_enabled = TRUE`. |
| `get_dm_user_ids` | `SELECT user_id FROM dm_users`; `[]` если пусто. |
| `get_convene_cooldown` | `SELECT last_convene_at ...`; `0` если нет. |
| `set_convene_cooldown` | Upsert по `chat_id`, `last_convene_at = EXCLUDED.last_convene_at` (прямое присваивание). |
| `get_convene_state` | `SELECT active, stopped, started_at ...`; `dict` или `None`; `active`/`stopped` — Python `bool`. |
| `set_convene_state` | Upsert по `chat_id`; `active`/`stopped` как `bool()`. |
| `update_convene_state` | Условный `UPDATE`: если `active is not None` → `SET active`; если `stopped is not None` → `SET stopped`; `bool()` конвертация. |
| `migrate_chat_id` | См. раздел 5, 8 операций, атомарно, `old_chat_id == new_chat_id` → ранний возврат. |

### Проверка соответствия схеме `001_initial.sql`

Все 28 методы имеют прямое отображение на таблицы/столбцы схемы. Нет пропущенных таблиц. Отличия типов (INTEGER → BIGINT, INTEGER → BOOLEAN) обрабатываются через явную конвертацию `bool()` и литералы `TRUE`/`FALSE`.

---

## 7. Утверждённая тестовая матрица (PostgreSQL, `pg_pool` + `clean_db`)

Все репозиторные SQL тестируются на живой PostgreSQL через `pg_pool`/`clean_db`. In-memory SQLite не заменяет интеграционные тесты.

### Общая матрица (каждый метод: normal / missing record / conflict & constraint / type conversion / edge case)

Каждый из 28 методов покрывается сценариями: нормальное поведение, отсутствующая запись, конфликт `ON CONFLICT` / ограничения CHECK / NOT NULL / PK, преобразование типов (BOOLEAN), граничные случаи. Подробная матрица была утверждена в подготовке Step 3.

### Специфичные сценарии `migrate_chat_id`

**Сценарий A — целевой chat пуст (создание новых записей):**
- `old_chat_id=100` содержит данные (users, cooldown, state, exceptions); `new_chat_id=200` — пуст.
- После миграции: `get_users_for_chat(100)` → `[]`; `get_users_for_chat(200)` — все перенесённые записи; cooldown/state/exceptions перенесены в chat 200.

**Сценарий B — целевой chat уже содержит данные (слияние/merge):**
- Оба чата содержат данные.
- Users: `ON CONFLICT(chat_id, user_id) DO UPDATE SET` — подробная семантика полей (см. раздел 6, пункт 1).
- Cooldown: `GREATEST(existing, excluded)`.
- State: `active`/`stopped` через `MAX` (boolean OR), `started_at` — если target `active = TRUE` → сохранить `started_at` целевой; иначе — `excluded.started_at`.
- Exceptions: `INSERT ... ON CONFLICT DO NOTHING` + `DELETE` по `old_chat_id`.

**Сценарий C — исходный chat пуст, целевой содержит данные (не должен затронуть целевой):**
- `old_chat_id=100` — пуст; `new_chat_id=200` — содержит тестовые записи.
- Перед миграцией: сохранить полный снимок целевых записей (все поля всех 4 таблиц для `chat_id=200`).
- Выполнить `migrate_chat_id(100, 200)`.
- После: сравнить текущее содержимое целевых записей со снимком — **идентично**; `COUNT(*) WHERE chat_id = 100` == 0 по всем 4 таблицам.
- Не проверять `schema_migrations` в этом сценарии (принадлежит тестам миграционной инфраструктуры).

**Сценарий D — `old_chat_id == new_chat_id`:** ранний возврат, ноль SQL-операций.

**Сценарий E — rollback при искусственной ошибке:** вызвать ошибку на одной из 8 операций, проверить, что все изменения откатаны (состояние таблиц unchanged), транзакция отменена.

### Тесты транзакционности

Для `migrate_chat_id`, `set_global_mute`, `clear_global_mute`, `remove_chat` — проверить, что при ошибке на любой из вложенных операций никакие частичные изменения не фиксируются.

---

## 8. Текущая точка остановки и следующий шаг

**Точка остановки:** подробная подготовка к Stage 1, Step 3 завершена. Все 28 методов утверждены, семантика SQL зафиксирована, тестовая матрица включая сценарии `migrate_chat_id` (A, B, C, D, E) согласована. Реализация `infrastructure/db/repositories.py` **ЕЩЁ НЕ НАЧАТА**.

**Следующий шаг (первая задача новой сессии):**
1. Изучить handoff (`.kilo/handoff.md`) и эту подготовку.
2. Составить план первого шага реализации: создать `infrastructure/db/repositories.py` с 28 async-функциями.
3. Первой реализовать одну функцию (например, `add_or_update_user` или `get_user_mode`) и покрыть её тестами — малый изолированный итерируемый шаг в согласии с AGENT_RULES.md.
4. Двигаться по одному методу за шаг, не коммитить без согласования с владельцем проекта.

**Никаких изменений кода, коммитов или начала реализации сейчас.**

---

## 9. Рабочие правила (AGENT_RULES.md) и ограничения

- **Pragmatic Precision:** правильный, читаемый, поддерживаемый код; без過-инжиниринга, speculate-функций, redundant логики.
- **Step-by-step:** один шаг за раз; не начинать следующий без завершения и верификации текущего; дождаться подтверждения/результатов тестов перед продолжением.
- **Inspect before modifying:** изучить существующие файлы, переиспользовать логику, не дублировать функциональность.
- **Preserve architecture:** не перезаписывать целые файлы при локальной модификации достаточной; не менять работающую реализацию без обоснования.
- **Targeted modifications:** минимальный объём, соответствие архитектуре, изоляция от несвязанного функционала.
- **Strict fact-checking:** не выдумывать API, поведение библиотек, результаты тестов. Если данных недостаточно — сказать "Insufficient data available".
- **No comments in code** unless asked.
- **No secrets:** никогда не хардкодить токены/ключи/пароли; не выводить их в логи и отчёты.
- **No commits without owner approval:** `git commit`, `git push` только по прямому запросу пользователя.
- **No new functions without TZ:** не добавлять функции, не предусмотренные техспецификацией, без согласования.
- **No real network in tests:** никаких реальных запросов к Telegram/PostgreSQL в unit-тестах; интеграционные тесты требуют `SUPABASE_TEST_DSN` и живую PostgreSQL.
- **Response structure:** Implementation plan → Current step → Result → Verification (кратко, без лишних вступлений/заключений).
- **Язык ответа:** совпадает с языком пользователя (русский).

---

**Handoff готов. Ожидаю подтверждения для начала реализации Stage 1, Step 3.**
