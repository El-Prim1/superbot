# Этап 2 — Технический проект SuperBot (архитектура, не реализация)

> Проектирование. Исходники и конфигурация не изменены. Файлы кода не созданы, зависимости не установлены, коммитов нет, реализация не начата.
> Всё обосновано аудитом (Этап 1) и согласованными решениями. Пути/строки — как в аудите.
> Реальные секреты в отчёт не выводятся.

## Согласованные решения (эталон)
1. SuperBot — самостоятельное приложение; исходные репозитории сохраняются отдельно.
2. Единый фреймворк: Python + aiogram 3. pyTelegramBotAPI в итоговом приложении нет.
3. Supabase PostgreSQL — единственная постоянная БД; FSM MemoryStorage — только временные игровые сессии; Redis не используем.
4. Новая БД с нуля; данные ZovBot не переносим.
5. Один бот/токен; настройки и управление модулями — в личных сообщениях.
6. APScheduler сохраняется и адаптируется для async.
7. Существующие интерфейсы/сценарии модулей сохраняются; изменения UI без согласования запрещены.
8. Тестирование с начала; GitHub Actions запускает проверки.
9. Оба исходных бота созданы владельцем; лицензионных ограничений нет (проверить секреты и Git-историю).

---

## 1. Целевая архитектура SuperBot

- Стек: Python + aiogram 3 (async), Supabase PostgreSQL (единственная персистентность), FSM MemoryStorage (только временные игровые сессии), APScheduler (async), long polling. Один бот/токен. Настройки — в ЛС.
- Разграничение состояния/данных: игровое FSM → MemoryStorage (как mafia `main.py` + `LastActivityMiddleware`/`fsm_cleanup_task`); постоянные сущности ZovBot (пользователи/режимы/mute, состояние созыва/cooldown, DM-пользователи, пины) → PostgreSQL.
- Слои: `bot/` (aiogram: Dispatcher/Router/middleware/UI), `domain/` (чистая бизнес-логика без aiogram/telebot/SQL), `infrastructure/db/` (repositories PG + миграции), `infrastructure/telegram/` (адаптер Telegram), `workers/` (планировщик/фоновые задачи).
- Точка входа: единый entrypoint (например `superbot/main.py`): config → подключение к БД → регистрация роутеров → запуск APScheduler → `dp.start_polling(bot)`; `finally` — остановка планировщика, закрытие пула, graceful shutdown (SIGTERM/SIGINT). Аналоги: mafia `main.py:70-106`, ZovBot `zovbot/main.py:22-40`.
- Регистрация Router: единая точка сборки (аналог `handlers/__init__.py` mafia:10-21) с осознанным порядком (специфичные FSM → общие/текстовые → навигация).
- Взаимодействие модулей: модули вызывают `domain` + `repositories`, не дёргают Telegram напрямую (кроме тонких adapter-вызовов).
- Конфиг: единый `config` (env): `BOT_TOKEN`, `DATABASE_URL` (Supabase), `SCHEDULER_TIMEZONE`, `PORT`, константы исходников (`MUTE_DURATION_SEC=3600`, `CONVENE_COOLDOWN_SEC=60`, `CHUNK_SIZE=5`, `CHUNK_DELAY_MIN/MAX=1.0/2.0`, `MAX_SEND_RETRIES=3`, `SEND_TIMEOUT_SEC=30`, FSM TTL 24ч — `middlewares/last_activity.py:10`).
- Почему aiogram: mafia уже на aiogram (async/Router/FSM/CallbackData); ZovBot-логика переносится в domain/infrastructure, второго фреймворка в проде нет.

## 2. Полная структура каталогов

```
superbot/
├─ main.py                  # entrypoint: config → db → routers → scheduler → polling
├─ pyproject.toml / requirements.txt
├─ .env.example
├─ .gitignore
├─ config/settings.py       # конфиг из env (единственный источник)
├─ core/
│  ├─ logging.py            # логирование (аналог zovbot/utils/logger.py; без файловой ротации на хосте по необходимости)
│  ├─ telegram_adapter.py   # обёртки над aiogram: send/edit/copy/delete, форматы
│  ├─ keyboards.py          # общие inline/reply (аналог mafia utils/keyboards.py)
│  ├─ text_utils.py         # нормализация/санитизация/mentions (advo_module, helpers)
│  └─ ui/
│     ├─ single_screen.py   # single-screen + история + «Назад» (mafia utils/single_screen.py)
│     └─ navigation.py      # история/состояние экрана
├─ domain/
│  ├─ mafia/
│  │  ├─ reveal/            # шаблоны (texts.py), парсер дампа (parser.py), выбор шаблона
│  │  ├─ advocate/          # нормализация/фильтрация (advo_module.py)
│  │  └─ lists/             # определение роли по словам, сбор (texts.py/logic.py)
│  ├─ group/
│  │  ├─ convene.py         # чанки/cooldown/floodwait/backoff (convene_service.py)
│  │  ├─ notify.py          # DM-дубль по режимам (notify_service.py)
│  │  ├─ mute.py            # per/global mute/исключения/очистка (mute_service.py)
│  │  └─ settings.py        # меню/чаты/режимы/пагинация (settings_service.py)
│  └─ models/               # доменные структуры (если нужны)
├─ infrastructure/
│  ├─ db/
│  │  ├─ pool.py            # пул подключений
│  │  ├─ repositories/      # users, mutes, convene, dm, pins, chats (по аналогии repositories.py)
│  │  └─ migrations/        # миграции PostgreSQL (Alembic или ручные DDL)
│  └─ scheduler/
│     └─ tasks.py           # напоминания, распинг мутов, восстановление (scheduler.py)
├─ handlers/
│  ├─ group/                # group_handlers.py, dm_handlers.py, callbacks.py (под aiogram)
│  ├─ mafia/                # reveal/advocate/lists/main_menu/back_btn (mafia handlers)
│  └─ __init__.py           # сборка и порядок Router
├─ workers/scheduler.py     # APScheduler: start/stop, restore, ошибки
├─ tests/
│  ├─ unit/                 # чистые domain-функции
│  ├─ integration/          # repositories против PostgreSQL (testcontainers/локальный PG)
│  └─ handlers/             # aiogram-хэндлеры (mocked bot/update)
└─ deploy/Dockerfile        # + health endpoint (аналог mafia main.py:29-43)
```

## 3. Схема PostgreSQL (сущности ZovBot, без лишних таблиц)

Источник: `zovbot/database/db.py:create_tables()` (7 таблиц) и `repositories.py`. Отображаем 7 сущностей; лишние не добавляем.

```
users                 -- (chat_id, user_id) PK
  chat_id      BIGINT NOT NULL
  user_id      BIGINT NOT NULL
  username     TEXT NULL
  first_name   TEXT NOT NULL
  last_seen    BIGINT NOT NULL            -- unix ts
  mode         TEXT NOT NULL DEFAULT 'both'   -- both | dm_only | chat_only
  muted_until  BIGINT NOT NULL DEFAULT 0        -- per-chat mute
  PRIMARY KEY (chat_id, user_id)
  INDEX idx_users_chat_id (chat_id)
  CHECK mode IN ('both','dm_only','chat_only')

global_mutes          -- глобальный mute
  user_id      BIGINT PRIMARY KEY
  muted_until  BIGINT NOT NULL

global_mute_chat_exceptions  -- чаты, где глобальный mute не действует
  user_id  BIGINT NOT NULL
  chat_id  BIGINT NOT NULL
  PRIMARY KEY (user_id, chat_id)

dm_users              -- принимающие DM
  user_id      BIGINT PRIMARY KEY
  dm_enabled   INTEGER NOT NULL DEFAULT 1

convene_cooldown      -- cooldown созыва на чат
  chat_id          BIGINT PRIMARY KEY
  last_convene_at  BIGINT NOT NULL

convene_state         -- состояние активного созыва
  chat_id     BIGINT PRIMARY KEY
  active      INTEGER NOT NULL DEFAULT 1
  stopped     INTEGER NOT NULL DEFAULT 0
  started_at  BIGINT NOT NULL

global_mute_pins      -- пин уведомления о global mute (для распинга)
  user_id      BIGINT PRIMARY KEY
  chat_id      BIGINT NOT NULL
  message_id   BIGINT NOT NULL
  muted_until  BIGINT NOT NULL
```

- Отображение: SQLite INTEGER → BIGINT (id/таймстемпы), TEXT для username/mode, `first_name NOT NULL` сохраняем. Индексы/ограничения — по исходнику (PK/INDEX).
- FK не добавляем: исходник без FK (`db.py` только PK/INDEX), удаление чата делается явно (`remove_chat`, `repositories.py:22-44`). Это сохраняет логику `migrate_chat_id`/`remove_chat` (merge-политика: `MAX`, приоритет mode, `COALESCE`).
- `migrate_chat_id`/`remove_chat` (repositories.py:47-130, 22-44) — реализовать транзакцией, сохранив merge-политику. Поведение не менять.
- Repositories: адаптировать `repositories.py` (389 строк) под async-PG (или sync + `to_thread`); SQLite-специфику (`?`, `PRAGMA`) убрать, `ON CONFLICT DO UPDATE`/агрегаты сохранить по смыслу. Имена/семантика — не менять.
- Миграции: Alembic или версионированные DDL; стартовая схема = выше; применение при деплое; резервная копия Supabase перед изменениями. Данных переносить не нужно (решение 4).

## 4. Карта переноса Mafia Assistant

Принцип: чистые логики/шаблоны — как есть; aiogram-специфику (FSM/CallbackData/Message/CallbackQuery/send_or_edit_screen) — в handlers/core.ui, вызывая domain.

| Исходный модуль | Куда | Что переносится | Что адаптируется |
|---|---|---|---|
| `modules/reveal/texts.py` (REVEAL_TEMPLATES, ROLE_NAMES, DUMP_PATTERN) | `domain/mafia/reveal/` | как есть | — |
| `modules/reveal/parser.py` (`parse_table_dump`, `build_reveal_texts`) | `domain/mafia/reveal/` | как есть | — |
| `modules/reveal/logic.py` (`process_role_selection`, `process_number_click`, `_send_sheriff_options`, `process_forwarded_reveal`, `process_template_selection`) | `handlers/mafia/reveal/` + `domain/mafia/reveal/service.py` | FSM-флоу/вывод/колбэки | aiogram FSM/adapter; `build_reveal_texts` → domain |
| `modules/advocate/advo_module.py` (нормализация/фильтрация) | `domain/mafia/advocate/` | как есть (чистая логика) | — |
| `modules/advocate/logic.py` (`process_game_log`, lock/debounce 0.8с) | `handlers/mafia/advocate/` + `domain/mafia/advocate/service.py` | FSM-сессия, per-session lock | aiogram FSM/adapter; вывод через adapter |
| `modules/lists/texts.py` (REQUIRED_WORDS, VICTIM_WORDS, TRUE_MAFIA_ROLES, LIST_TEMPLATE) | `domain/mafia/lists/` | как есть | — |
| `modules/lists/logic.py` (`process_forwarded_message_or_text`, `process_ready_button`, `process_role_click`) | `handlers/mafia/lists/` + `domain/mafia/lists/service.py` | FSM/определение роли/сбор/финал | aiogram FSM/adapter; чистые → domain |
| `modules/*/states.py` (RevealState, AdvocateState, CreateList, CallbackData) | `handlers/mafia/*/states.py` | как есть (aiogram FSM/CallbackData) | — |
| `modules/*/keyboards.py`, `handlers/*.py` (UI/роутеры) | `handlers/mafia/*` + `core/keyboards.py`, `core/ui/single_screen.py` | UI/навигация | унифицировать с общими утилитами |
| `middlewares/{last_activity,auto_delete}.py` | `core/middleware/` | логика (24ч TTL, автоудаление) | aiogram (уже aiogram — почти как есть) |
| `utils/{keyboards,single_screen,table_dump}.py` | `core/` (мерж) | как есть | мерж с ZovBot-утилитами, убрать дубли |

FSM сохраняется: те же StatesGroup/состояния/переходы (по коду mafia); интерфейс (тексты/кнопки) — не менять (решение 7). Single-screen оставить в `core/ui/single_screen.py` и использовать во всех модулях.

## 5. Интеграция ZovBot под aiogram 3

Принцип: бизнес-правила → `domain/group`; SQL/вызовы → `infrastructure`; хэндлеры/колбэки → aiogram Router. telebot не переносим; транспорт — aiogram.

| Исходный элемент | Куда | Адаптация |
|---|---|---|
| `handlers/group_handlers.py` | `handlers/group/group.py` | `message_handler(commands=)` → aiogram `Command`/`F.text`; `chat_types` → `ChatType.GROUP/SUPERGROUP`; текстовые алиасы — `F.text` + сравнения |
| `handlers/dm_handlers.py` | `handlers/group/dm.py` | `chat_types=["private"]` → `ChatType.PRIVATE`; команды/колбэки |
| `handlers/callbacks.py` | `handlers/group/callbacks.py` | строковые `callback_data` (`menu:`,`mode:`,`mute:`,`global_mute`) → CallbackData (или строки при приоритете UI-совместимости; рекомендую CallbackData, UI-тексты не менять) |
| `services/convene_service.py` | `domain/group/convene.py` + adapter | бизнес-логика (админ/cooldown/чанки/FloodWait/retry/backoff/удаление недоступных) в domain; `send_message`/`get_chat_member` → adapter + repositories |
| `services/notify_service.py` | `domain/group/notify.py` | решение «кто получает DM» (режимы+mute) в domain; отправка — adapter |
| `services/mute_service.py` | `domain/group/mute.py` | правила mute/исключений/очистки в domain; операции — repositories |
| `services/settings_service.py` | `domain/group/settings.py` + `core/keyboards.py` | тексты/пагинация/режимы — домен+UI; сценарии не менять |
| `database/repositories.py`, `db.py` | `infrastructure/db/` | SQL → PostgreSQL (схема §3) |
| `scheduler.py` | `workers/scheduler.py`, `workers/tasks.py` | APScheduler AsyncIOScheduler (§6) |
| `utils/helpers.py` (`format_mention`, `is_admin`, `build_convene_text`) | `core/text_utils.py`/`domain` | как есть; `is_admin` — adapter |
| `utils/logger.py` | `core/logging.py` | адаптировать (можно без файловой ротации на хосте) |

Сохраняются: mute 1ч (`MUTE_DURATION_SEC=3600`), cooldown 60с, чанки 5, floodwait/backoff, режимы `both/dm_only/chat_only`, очистка mute при отправке, пины/распинг, пагинация 5, админ-only `/zov`. UI-тексты/сценарии — не менять.

## 6. Фоновые задачи (APScheduler)

- Вид: `AsyncIOScheduler` (замена `BackgroundScheduler` — `scheduler.py:8,105-129`).
- Задачи (по исходнику): еженедельные напоминания (пн 10:00, `WEEKLY_REMINDER_DAY/HOUR` — `config.py:17-18`); распинг глобальных мутов по времени (`schedule_global_mute_unpin`/`_unpin_global_mute` — `mute_service.py:20-54`, `scheduler.py:22-80`).
- Запуск/остановка: в entrypoint `scheduler.start()` перед polling; `finally` `scheduler.shutdown(wait=True)` (аналог `stop_scheduler` — `scheduler.py:132-140`). Graceful shutdown также закрывает пул БД.
- Восстановление после рестарта: `_restore_global_mute_pins` (`scheduler.py:63-80`): пропущенные распинги выполняются, будущие планируются по `muted_until`; состояние пинов из БД (`global_mute_pins`) — устойчиво к рестарту.
- Ошибки: каждая задача в try/except (`scheduler.py:92-101`), логирование, без падения планировщика; ошибки unpin логируются (`scheduler.py:28-31`); сеть/Telegram не роняют воркер.
- Дубликаты/идемпотентность: job id + `replace_existing=True` (`scheduler.py:42-49`); еженедельные — cron. При нескольких инстансах нужна единственность (вопрос, §9).
- Очистка FSM: `fsm_cleanup_task` (mafia `main.py:46-66`) — asyncio-таск при MemoryStorage/одном инстансе; при persistent-хранилище убрать/адаптировать.

## 7. Настройки и управление (без новых сценариев)

- Групповые (исходник `group_handlers.py`, `README.md`): `/zov [reason]` (админ/владелец; cooldown 60с; чанки 5; floodwait/backoff; удаление недоступных), `/zovstop`, `/zovusers` (кол-во в БД), `/unzov` (per-chat mute 1ч), `/unzov_all` (в ЛС), `/zovsettings`/меню — только в ЛС. Текстовые алиасы: «сбор/зов/сбор [причина]», «зовстоп/zovstop», «участники».
- Личные (`dm_handlers.py`, `callbacks.py`, `keyboards.py`): `/start`, `/menu` (чаты, пагинация 5), `/zovsettings`, `/unzov_all`, `/zovcommands`; колбэки: выбрать чат → режимы (both/dm_only/chat_only), mute в чате, глобальный mute (с подтверждением), настройки/помощь.
- Управление модулями: отдельного переключателя модулей в коде нет — «управление» сводится к настройкам чатов/режимов/мутам. Новый сценарий не придумываю; при необходимости — открытый вопрос (§9).
- Права: `/zov`/`/zovstop` — только админы/владелец (`is_admin` — `helpers.py:19-30`, `convene_service.py:96`, `stop_convene:75-77`); остальное — по режимам. Интеграция с мафи-чатами не задана — открытый вопрос.
- Требует согласования: (a) взаимодействие мафи-воркфлоу с mute/режимами/созывом; (b) наличие/форм «управления модулями»; (c) поведение `/unzov_all` в группе (в исходнике — только сообщение «только в ЛС»).

## 8. Инфраструктура

- Render: long polling + HTTP health endpoint. Аналог mafia: fake aiohttp на `PORT`, `/` → 200 (`main.py:29-43`) для Render/UptimeRobot. Один процесс: polling + health (или отдельный health-процесс по нагрузке). Render даёт `PORT`.
- Supabase PostgreSQL: `DATABASE_URL`/ключ в env; пул; миграции при деплое (не без версии на каждом рестарте); резервные копии Supabase. RLS/доступ — на стороне Supabase; приложение использует service-ключ/DSN (уточнить модель — §9).
- Long polling: `dp.start_polling`; при масштабировании — webhook (опционально). Один инстанс = один polling.
- Health endpoint: `/` 200 (liveness); `/health` с проверкой БД — опционально (не для MVP).
- Логирование: structured, INFO; без файлов на ephemeral FS (аналог `zovbot/utils/logger.py` без RotatingFileHandler на хосте или с rotaцией при persistent FS); секреты не логировать.
- Переменные окружения: `BOT_TOKEN`, `DATABASE_URL`, `SCHEDULER_TIMEZONE`, `PORT`, константы (по умолчанию из исходников). `.env` только локально; `.env.example` без значений.
- Graceful shutdown: SIGTERM/SIGINT → остановить polling, `scheduler.shutdown`, закрыть пул БД, завершить health-сервер. Аналог `try/finally` mafia `main.py:102-106` и `stop_scheduler` `scheduler.py:132-140`.
- Деплой: единый Dockerfile; health; (опционально) миграции отдельным шагом/контейнером.

## 9. План тестирования (с начала — решение 8)

- Unit: чистые `domain`-функции — нормализация/фильтрация (`advo_module`), определение роли (`lists`), шаблоны/парсер (`reveal`), правила mute/mode/исключений, cooldown/чанки, тексты/пагинация. Без telebot/aiogram.
- Интеграционные (repositories): против реального PostgreSQL (testcontainers/локальный PG). Перенос логики ZovBot: `migrate_chat_id` (merge/идемпотентность), `remove_chat` (очистка своего чата) — аналог `test_chat_migration.py`; mute/global mute/исключения — аналог `test_mute_service.py`; membership/pruning — аналог `test_menu_membership.py`. Переписать под async-PG (сейчас `sqlite3 :memory:` + патчи `get_connection`).
- Тестовая среда PG: отдельный контейнер/БД, чистка между тестами, миграции применяются; изоляция от продакшена.
- Telegram-обработчики: мокать bot/update; проверка маршрутизации/состояний/ответов (aiogram Dispatcher + фикстуры update), FSM-переходы, колбэки (CallbackData); без сети Telegram.
- GitHub Actions: lint/формат (по выбору), unit (быстро, без PG), интеграционные (сервис PG/контейнер), handlers-тесты при пуле; кэш зависимостей; без секретов бота (мокаем). Покрытие начинать с domain/repositories.
- Сейчас: Mafia — 0 тестов; ZovBot — 3 unittest под SQLite. План: расширить/перенести, добавить unit для domain.

## 10. Безопасность

- `.env`/`.gitignore`: `.env` игнорируется; `.env.example` — только ключи без значений. В локальном `mafia-assistant-bot/.env` есть реальный `BOT_TOKEN` (значение не выводим). Требуется **ротация токена** и проверка, что он не в git/публичных репозиториях; проверить `ZovBot/.env` (может содержать токен).
- Git-история: проверить `git log`/раскладку на закоммиченные секреты в обоих исходных репозиториях и `superbot`. Если токен коммитился — ротация + (по решению владельца) очистка истории; не выполняю.
- Секреты в коде/логах: не логировать токены/DSN; `DATABASE_URL` в env/secret-менеджер.
- Доступ к БД: минимальные права приложения; Supabase ключи не в клиенте; (при применимости) RLS.
- Ввод/UI: санитизация/нормализация (`advo_module.py` NFKD/diacritics; `helpers.py` html.escape); защита от инъекций; лимиты/чанки по исходникам.
- Права: проверка админа на сервере (не только кнопка) — `is_admin` в domain/adapter.
- Результат: перечислить проверено/требует ротации/уточнить; реальные значения не показывать.

## 11. Порядок интеграции компонентов (этапы)

1. Скелет: entrypoint, config, health, logging, пул БД-заглушка, сборка Router (без бизнес-логики).
2. Схема PG + миграции + repositories (перенос смыслов ZovBot), unit/integration на PG.
3. Перенос «группового» (convene/mute/notify/settings) в aiogram через domain+adapter; smoke (convene-чанки, mute, migrate/remove chat).
4. Перенос «мафи»-воркфлоу (reveal/advocate/lists) как FSM-модуль; чистые логики/шаблоны; single-screen в общий UI.
5. Унификация UI/колбэков/санитизации/нормализации; единый config.
6. Планировщик/фоновые задачи в одном месте (AsyncIOScheduler, restore, ошибки).
7. CI/тесты/нагрузка, деплой, (опционально) миграция данных — сейчас не нужна (решение 4).
Каждый этап независим; границы: не менять поведение, не смешивать фреймворки, коммит по требованию.

## 12. Критерии завершения этапов

1. Скелет: запускается, health 200, конфиг валиден, БД подключается (smoke), логи работают; без бизнес-логики.
2. Схема/миграции/repositories: 7 сущностей, миграции применяются, тесты `migrate_chat_id`/`remove_chat`/mute проходят на PG.
3. Групповой модуль: `/zov`/`/zovstop`/cooldown/чанки/mute/режимы/DM-дубль/пагинация — smoke + интеграционные зелёные; UI-тексты совпадают с исходником.
4. Mafia-модуль: reveal/advocate/lists FSM-переходы/вывод, фильтрация/нормализация, парсер дампа — тесты зелёные; интерфейс без изменений.
5. Унификация: единые keyboards/UI/санитизация, без дублей; smoke обеих групп фич в одном процессе.
6. Планировщик: старт/стоп, восстановление пинов после рестарта, ошибки не роняют процесс; graceful shutdown (SIGTERM) проверяется.
7. CI зелёный (unit+integration+handlers), деплой на Render, health OK, README обновлён.

## 13. Открытые вопросы (решение владельца)

1. Управление модулями: отдельного переключателя нет — нужна ли фича (и как выглядит), или «управление» = только настройки/режимы/mute? (Иначе придётся придумывать сценарий — запрещено.)
2. Пересечение мафи и сборов: как мафи-воркфлоу соотносится с mute/режимами/созывом (участники, DM-дубль, конфликт мутов)? Нужна явная спецификация.
3. Модель доступа Supabase: service-ключ vs RLS/пользователи; регион/лимиты; авторизация приложения в PG.
4. Масштабирование: один инстанс (long polling) или несколько; при нескольких координация FSM (MemoryStorage) и APScheduler; Redis не используем — как обеспечить единственность планировщика/FSM?
5. FSM-хранилище: подтвердить допустимость MemoryStorage при целевом деплое (один инстанс/перезапуск теряет FSM — приемлемо?).
6. Деплой/health: Render-политика (отдельный health-процесс?), webhook vs polling при росте.
7. Тесты/CI: минимальный набор и порог покрытия; testcontainers в CI.
8. История/секреты: подтвердить ротацию токена (маfia `.env` содержит реальный) и проверку Git-истории; нужна ли очистка истории.
9. Данные: подтвердить, что переноса нет (решение 4) и что `users.db`/FSM-данные игнорируются.
10. Лицензия/источники: зафиксировать свободный перенос кода `El-Prim1/*` (решение 9).

## Рекомендуемый первый этап реализации (не начат)

Этап 0 — «Skeleton + БД-каркас» (самый маленький независимый кусок):
- Создать новый репозиторий/каталог SuperBot (исходные сохраняются), единый `main.py` с aiogram: config (env), health endpoint (`/` 200, аналог mafia `main.py:29-43`), logging, сборка Router, polling с `finally`-завершением.
- Подключиться к Supabase PG (пул), применить начальные миграции = схема §3 (7 таблиц), базовые repositories для `users`/`mutes`/`convene_state`/`convene_cooldown`/`dm_users`/`global_mute_pins` (перенос смыслов из `repositories.py`, SQL адаптирован под PG).
- CI: unit-тесты чистых утилит (нормализация/пагинация/константы) + интеграционные smoke на PG (создать/получить пользователя, mute, convene state/cooldown) на тест-контейнере.
- Критерий завершения: приложение стартует на Render с health 200 и polling; миграции применяются; смоук-repositories проходит на PG; CI зелёный; секреты в env/secret-менеджер (и подтверждена ротация известного токена). Без переноса данных (решение 4), без новых UI-сценариев.

Этап даёт проверяемую основу (инфраструктура + БД + CI) до переноса функциональности, минимально затрагивая существующее поведение.
