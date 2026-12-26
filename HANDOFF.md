# SuperBot — Coding Agent Handoff

## 1. Project objective

SuperBot is intended to become one Telegram bot and one application that combines the existing ZovBot group/DM features with the Mafia Assistant game functionality. The repository currently contains the migrated ZovBot components; Mafia Assistant migration has not started. `handlers/mafia/` exists but has no implementation.

Approved target stack and deployment direction:

- Python 3.11+; current CI runs Python 3.11.
- aiogram 3 for Telegram updates and Bot API; current dependency is `aiogram==3.30.0`.
- PostgreSQL, accessed asynchronously through asyncpg. Supabase PostgreSQL is the approved production database.
- APScheduler `AsyncIOScheduler` for reminders and delayed unpin work.
- Telegram long polling, with an aiohttp `/health` endpoint.
- Render is the target deployment platform in the approved Stage 2.8 specification.
- GitHub Actions runs unit and PostgreSQL integration jobs.

The project’s intended feature areas are:

- **Convene**: group participant snapshots, group chunks, stop/start state and optional DMs.
- **Notify**: allowlist-checked direct messages.
- **Mute**: per-chat/global mute rules and global-mute exceptions.
- **User Settings**: private menus, per-chat modes, mute actions and pinned global-mute confirmations.
- **Group lifecycle**: group membership tracking and the not-yet-implemented 30-day retention step.
- **Mafia Assistant**: future game features; not migrated yet.

## 2. Architecture and mandatory constraints

### Current layout

- `domain/`: pure models and rules, including `domain/group/` and `domain/mute/`.
- `services/`: application behavior and Protocol ports (`group`, `mute`, `notify`, `user`).
- `infrastructure/db/`: asyncpg pool, repository functions and ordered SQL migrations.
- `infrastructure/telegram/`: aiogram adapters and keyboards.
- `infrastructure/scheduler/`: APScheduler lifecycle and ZovBot jobs.
- `handlers/group/`, `handlers/private/`: ZovBot Telegram routers and handlers.
- `handlers/mafia/`: currently empty of application behavior.
- `main.py`: constructs dependencies, registers routers and starts/stops scheduler, HTTP health endpoint and polling.
- `tests/unit/`, `tests/integration/`: unit tests and PostgreSQL-backed integration tests.
- `.github/workflows/ci.yml`: required `unit` and `integration` jobs.
- `AGENT_RULES.md`: repository development instructions. No root `AGENTS.md` was present at handoff creation.

### Dependency and implementation rules

- Keep Domain independent of aiogram, asyncpg, repositories and Telegram infrastructure.
- Services own application logic and define Protocols; Infrastructure implements persistence, Telegram and scheduling behavior.
- Use async runtime operations and PostgreSQL as the persistent source of truth.
- Preserve existing user-visible text, button order, callback data, command behavior and business semantics unless the user approves a change.
- Reuse existing services/repositories/scheduler. Avoid parallel application architecture and unnecessary abstractions.
- Do not introduce SQLite, pyTelegramBotAPI/`telebot`, Redis, distributed locks, blocking work, or `time.sleep`.
- Do not start Mafia Assistant migration before the user approves the corresponding stage.

### Database and migration conventions

- Migration files are in `infrastructure/db/migrations/`, sorted by filename and applied by `infrastructure/db/migrate.py`.
- `schema_migrations` records applied versions. The runner serializes migration transactions with a PostgreSQL advisory transaction lock.
- Multi-statement repository operations use `async with pool.acquire()` and `async with conn.transaction()`; never issue manual transaction statements.
- Existing migrations are `001_initial.sql`, `002_convene_state.sql`, `003_global_mute_unpin_operations.sql`, and `004_global_mute_unpin_retry_state.sql`.
- Do not rewrite already-applied migrations. Add a new migration only when the approved step needs a schema change; preserve existing data and fail visibly on unsafe orphan/conflict conditions.

### Approved behavior and constraints

- Convene captures group recipients in a start-time snapshot; later mode/mute changes do not change that group snapshot. DM recipients may receive one batch refresh before send and remain subject to the DM allowlist.
- Group recipients are sent in ordered chunks of at most five users. Each chunk has at most three actual Telegram calls, including the initial attempt. Network/server failures may duplicate a send; delivery is not guaranteed. Do not claim exactly-once or at-least-once delivery.
- `/zovstop` prevents starting new chunks/retries and prevents later DMs. An in-flight HTTP request need not be force-cancelled.
- Mute is the combination of per-chat expiration, global mute, and per-chat global-mute exceptions; do not collapse the two mute types.
- Global Mute Unpin uses unique persistent operation IDs and independent scheduler jobs. The current pin row is only a pointer; old operations must coexist and may not delete or unpin a newer current pin.
- Global Mute Unpin processing attempts are bounded to five. A claim increments attempts atomically; valid leases are five minutes. Completion/retry/failure updates are lease-owned. Temporary Telegram errors retry with bounded backoff; `TelegramRetryAfter` uses its exact structured delay; confirmed-absent messages complete idempotently; permanent failures remain persisted with diagnostics.
- Scheduler must restore recoverable operations from PostgreSQL on startup and register the weekly reminder idempotently. Do not create another scheduler instance or start it at module import.
- The Stage 2.8 target is integration into the one SuperBot process, not a separate ZovBot app.

### Explicitly rejected approaches

- Separate ZovBot application or parallel architecture.
- Rewriting working Convene/Mute/Notify/scheduler functionality without evidence of a defect.
- Deleting users or mute records based on Telegram exception text.
- Silently skipping PostgreSQL integration tests or replacing them with mocks.
- Weakening/removing assertions to make CI green.
- Starting the scheduler at import time, duplicate router/job registration, or introducing external infrastructure/locks.
- Starting Stage 2.8.4 before Step 2.8.3 is complete and explicitly approved.

## 3. Development progress

Progress is verified against source files, migrations, Git history and available Actions runs. The project has completed the ZovBot migration steps listed below; this is not a claim that the whole SuperBot (including Mafia Assistant) is finished.

### Foundation and database

- Initial SuperBot structure, config, CI, health endpoint and async PostgreSQL access were added (foundation commit `544a684`; earlier project history contains initialization and migration/test commits).
- Repository operations for group/user membership, chat migration, modes, global/per-chat mute, DM allowlist and Convene state were added.
- Migration `001_initial.sql` creates the shared `groups` table and ZovBot tables. Migration `002_convene_state.sql` adds run ownership/timestamps and foreign keys from Convene state/cooldown to groups.

### Stage 2.1 — Convene

- Added Convene Domain models/rules and ordered chunking.
- Added Convene service, repository ports, Telegram adapter, bounded Telegram send retry, and orchestration for group chunks, stop checks and DM handoff.
- Added `002_convene_state.sql` and PostgreSQL repository coverage.
- Relevant history includes `e20f0da` (schema/state), `97cebbf` (Domain), `251d0f2` (service), `7bca324` (Telegram adapter), `f739f1a` (adapter retry), and `371b257` (orchestration).

### Stages 2.2–2.6 — Notify, Mute, Telegram infrastructure and handlers

- Notify service and Telegram DM adapter use the PostgreSQL DM allowlist.
- Mute service implements per-chat/global mute and global exceptions.
- Existing keyboard/text and Telegram infrastructure were carried into aiogram 3.
- Group and private router factories implement the migrated ZovBot scenarios.
- Relevant history includes `b9c53ac` (Notify), `04aad72` (Mute), `7717ef7` (keyboard work), `4676ae8` (group membership), and `9179a74` (private handlers/settings).

### Stage 2.7 — Scheduler jobs

- `ZovBotScheduler` has APScheduler lifecycle, weekly reminders and global-mute unpin job support.
- Weekly reminder behavior is Monday 10:00 in configured timezone, with DM allowlist, existing settings text/keyboard and mute-expiry information.
- Global mute unpin tracks operation identity, retries and expired-lease recovery.
- Relevant history includes `d97b33c`, `32d7a19`, `45160b4`, `f675c76`; prior step reports recorded 14 weekly reminder tests and 29 unpin tests. The later full suite and current CI results are listed below.

### Stage 2.8.1 — Global Mute Unpin storage and operation scheduler

- Migration `003_global_mute_unpin_operations.sql` introduced independently tracked unpin operations and backfilled old pins using `legacy:{user_id}` IDs.
- Migration `004_global_mute_unpin_retry_state.sql` added attempt count, diagnostics, failure timestamp and persistent `failed` state.
- Repository methods support atomic claims, five-minute leases, attempt limits, recovery, lease-owned transitions and operation-scoped completion/current-pointer cleanup.
- Scheduler jobs use `zovbot:global_mute_unpin:{operation_id}`. Each operation is independent and restored on scheduler startup.
- Operation scheduler commit: `b0ec7bc`. Actions run `51802734953` passed both `unit` and `integration`. Earlier intermediate failed runs were followed by fixes; do not treat them as the final result.

### Stage 2.8.2 — Handler and scheduler lifecycle integration

- Current `main.py` applies migrations, creates the PostgreSQL pool and bot, builds a shared service/adapter graph, registers Group and Private routers exactly once, starts the existing ZovBot scheduler, starts the health server and begins polling.
- Startup failure cleanup and shutdown order release scheduler, bot session, pool and HTTP runner. Scheduler restoration is performed by the existing scheduler startup method.
- User Settings now creates UUID-based operation records atomically with current-pointer update, schedules by operation ID, preserves previous operations on extension, and cleans only the matching pending operation after successful/confirmed-absent unpin. New operations do not use `legacy:{user_id}`.
- The group router’s specialized membership/migration handlers are registered before its catch-all group message handler so matching updates are reachable.
- Commit: `2e1d4aa2e990a24567a6ed597b9c211191b91d4d`.
- Local verification: unit tests `108 passed`; `python -m compileall -q .` passed; `git diff --check` passed. Local PostgreSQL integration collection could not run because `SUPABASE_TEST_DSN` was unavailable.
- GitHub Actions run [51805169095](https://github.com/El-Prim1/superbot/actions/runs/51805169095) passed: unit `108 passed`, PostgreSQL integration `119 passed`; no required job was skipped.

## 4. Current state and exact next task

### Repository state at handoff creation

- Branch: `main`.
- HEAD: `2e1d4aa2e990a24567a6ed597b9c211191b91d4d` (`Integrate ZovBot handlers and scheduler lifecycle`).
- Tracking: local `main` is aligned with `master/main`; remote named `master` points to `https://github.com/El-Prim1/superbot.git`.
- Working tree was clean immediately before creating this document. This handoff file itself is the only intended new uncommitted change.
- Current Step 2.8.2 status: implemented, committed, pushed, and both mandatory Actions jobs passed.

### Next task: Stage 2.8.3 — Group Lifecycle (30-Day Retention)

Do not implement it as part of this handoff task. The approved Stage 2.8 source document was available and specifies:

- When the bot leaves a group, retain group data for 30 days; do not delete immediately.
- If the bot returns within that period, restore normal operation using the existing data and cancel pending deletion.
- If it does not return, delete retained data after the 30-day period.
- Distinguish bot departure from an ordinary member leaving.
- Persist departure time or an equivalent retention deadline.
- Repeated departure events must be idempotent and must not extend retention unless the approved semantics require it; the source plan says no extension by default.
- Cleanup must be asynchronous, restart-recoverable, atomic for dependent records, and must not delete active groups.
- Concurrent bot return and cleanup must not cause data loss.
- Add PostgreSQL integration tests for preservation, return-before-expiry, expiry cleanup, idempotency, ordinary member departure, restart recovery, dependent records, active-group safety and concurrent return/cleanup.
- Reuse current database/repository/scheduler architecture where appropriate. Do not change unrelated user behavior or begin Mafia Assistant work.

Verified current gaps relevant to this step:

- `groups` currently has only `group_id` and `created_at` (`001_initial.sql`); no departure timestamp/retention deadline exists.
- `handle_bot_membership_changed()` ensures a group when the bot is present, but on `left`/`kicked` only logs and retains data. No retention cleanup job exists.
- `handle_left_chat_member()` handles ordinary users separately and removes only that user.
- `remove_chat()` deletes users, Convene cooldown/state and global-mute chat exceptions in a transaction. Review its dependent-record coverage before using it for retention cleanup; unpin operations also exist and must not be silently discarded.
- `002_convene_state.sql` has foreign keys from Convene state/cooldown to `groups`; other group records have no declared FK in `001_initial.sql`.

The behavior is approved in the Stage 2.8 plan, but the implementation has not started. Follow the original Stage 2.8 mandatory workflow: inspect only the relevant lifecycle/schema, present a concise implementation plan, and obtain the user’s approval for Step 2.8.3 before changing code. No Step 2.8.3 implementation result or test result exists yet.

**Step 2.8.4 must not start until Step 2.8.3 is completed and the user explicitly approves it.** Do not begin Mafia Assistant migration.

## 5. Development workflow and Git/CI

- Read `HANDOFF.md` and `AGENT_RULES.md` first, then verify the actual Git state and inspect only source relevant to the next task.
- Work one approved step at a time: present a concise plan, obtain approval, implement only that step, run focused and regression checks, inspect the diff, report exact results, and stop for approval before the next step.
- The user prefers sequential, bounded implementation. Do not reopen settled architecture, repeat completed work, or conduct recurring general audits without concrete evidence of a defect.
- Do not ask the user to reconfirm decisions already explicitly approved. Resolve ordinary implementation details independently within the approved scope. Stop and ask only when there is a genuine conflict with requirements, a material data-loss risk, or a change to user-visible behavior/approved architecture.
- **Git authorization for SuperBot:** the user has authorized the coding agent to commit and push important, in-scope SuperBot changes independently. For an approved implementation step, the agent may commit and push that step without asking for separate commit/push approval. Include only changes belonging to that step; never include unrelated working-tree changes. This authorization does not permit production deployment, production data changes, or starting a subsequent step without user approval.
- After pushing, wait for all mandatory GitHub Actions jobs, including unit and PostgreSQL integration tests. Do not report completion until the required jobs pass. If CI fails, inspect the exact failure, fix only confirmed in-scope defects, push the correction and verify the new run.
- Required CI workflow is `.github/workflows/ci.yml`: `unit` runs `pytest tests/unit -q`; `integration` uses PostgreSQL 15 and runs `pytest tests/integration -q` with `SUPABASE_TEST_DSN`.
- Never mask integration failures with skips, mocks in place of PostgreSQL, disabled assertions or `continue-on-error`.
- Report exact passed/failed/skipped counts; disclose unavailable local PostgreSQL and rely on the mandatory CI integration job for its actual result.
- Report changed files, migration impact, verification, commit hash and CI run.
- Do not deploy to production or change production data without explicit authorization.

## 6. Instructions for the next coding agent

1. Read this file and `AGENT_RULES.md`.
2. Verify branch, HEAD, working tree and current CI/source state; the values above describe the handoff creation point and may have changed.
3. Read the current group membership handlers, group-related migrations/repositories, scheduler ports/lifecycle and relevant PostgreSQL integration fixtures.
4. Continue from **Step 2.8.3 — Group Lifecycle (30-Day Retention)** only. Do not repeat completed work or run a general architecture audit.
5. First prepare a concise, focused implementation plan for Step 2.8.3 and wait for the user's approval. Do not modify application code before that approval.
6. Preserve the exact approved retention semantics. Do not invent a retention extension rule or discard pending global-mute unpin operations.
7. Once implementation is approved, complete only Step 2.8.3, commit and push its in-scope changes, and verify mandatory CI.
8. Do not start Step 2.8.4 before Step 2.8.3 is completed and the user explicitly approves it. Do not start Mafia Assistant migration.
9. If the real schema or concurrency model cannot safely support the approved behavior, explain the specific blocker before changing approved requirements.

## Information not verified

- Render deployment files/settings were not present in the repository file inventory; Render is the approved target from the Stage 2.8 specification, but deployment compatibility has not been checked or deployed.
- The original ZovBot and Mafia Assistant source repositories are not present in this repository tree; this document records migrated behavior and approved requirements available in the project and handoff inputs.
- Local PostgreSQL integration tests were unavailable at handoff creation because `SUPABASE_TEST_DSN` was unset; CI run `51805169095` is the verified PostgreSQL result.
