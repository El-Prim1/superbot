# SuperBot — Coding Agent Handoff

## 1. Project objective

SuperBot combines the existing ZovBot group/DM features with Mafia Assistant functionality. Mafia migration through Stage 3.4 has added the behavioral contract, domain/services, isolated UI and isolated FSM infrastructure; Mafia user handlers and entry points are not connected.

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
- **Group lifecycle**: group membership tracking and 30-day retention.
- **Mafia Assistant**: Reveal, Lists and Advocate domain/services and isolated UI are migrated; FSM activity tracking and TTL cleanup infrastructure is implemented but not registered. User handlers and entry points remain future work.

## 2. Architecture and mandatory constraints

### Current layout

- `domain/`: pure models and rules, including `domain/group/`, `domain/mute/` and `domain/mafia/`.
- `services/`: application behavior and Protocol ports (`group`, `mute`, `notify`, `user`, `mafia`).
- `infrastructure/db/`: asyncpg pool, repository functions and ordered SQL migrations.
- `infrastructure/telegram/`: aiogram adapters and keyboards.
- `infrastructure/scheduler/`: APScheduler lifecycle and ZovBot jobs.
- `handlers/group/`, `handlers/private/`: ZovBot Telegram routers and handlers.
- `handlers/mafia/`: isolated UI components and FSM middleware; no Mafia message/callback handlers or router registration.
- `infrastructure/mafia/`: in-memory FSM activity registry and TTL cleanup worker.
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
- Do not start a Mafia Assistant stage before the user approves that stage. Keep Mafia UI, FSM and handlers isolated from ZovBot.

### Database and migration conventions

- Migration files are in `infrastructure/db/migrations/`, sorted by filename and applied by `infrastructure/db/migrate.py`.
- `schema_migrations` records applied versions. The runner serializes migration transactions with a PostgreSQL advisory transaction lock.
- Multi-statement repository operations use `async with pool.acquire()` and `async with conn.transaction()`; never issue manual transaction statements.
- Existing migrations are `001_initial.sql` through `005_group_retention.sql`.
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

Progress is verified against source files, migrations, Git history and available Actions runs. The ZovBot migration steps and Mafia stages listed below are complete as noted; this is not a claim that the whole SuperBot is finished.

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

### Stage 2.8.3 — Group Lifecycle (30-Day Retention)

- Migration `005_group_retention.sql` adds nullable `groups.departed_at` and a partial index for retention cleanup.
- Bot departure is recorded only for active-to-absent `my_chat_member` transitions. Returning from `left`/`kicked` clears the retention state or recreates a purged group; repeated departure events do not extend the original deadline.
- The existing scheduler runs cleanup at startup and daily. Cleanup locks and rechecks each expired group, then atomically deletes `users`, `global_mute_chat_exceptions`, `convene_cooldown`, `convene_state` and `groups`.
- `global_mutes`, `dm_users`, `global_mute_pins` and all `global_mute_unpin_operations` are preserved. User and mute-exception writes serialize on the group row to avoid creating group-scoped orphan records during cleanup.
- PostgreSQL integration tests cover retention, cleanup scope, active-group safety, both concurrent return/cleanup lock orders and preservation of global/unpin data.
- Commits: `e08db9eb38ea3356131655a3d07179333b1acd15` (implementation), `a756199073493bc789cc89f9d608cc215024e52b` (integration lock-test detection fix).
- Local verification: unit tests `112 passed`; `python -m compileall -q .` and `git diff --check` passed. Local PostgreSQL integration tests were unavailable because `SUPABASE_TEST_DSN` was unset.
- GitHub Actions run [51917282065](https://github.com/El-Prim1/superbot/actions/runs/51917282065) passed: unit `112 passed`, PostgreSQL integration `124 passed`; no required job was skipped.

### Stage 2.8.4 — Final Integration Testing

- Reviewed the ZovBot application startup/shutdown wiring, migration runner, routers, Convene/Notify/Mute flows, global-mute pin lifecycle, weekly and unpin scheduler recovery, and 30-day group retention against the Stage 2.8 specification and current tests.
- Corrected the retention cleanup cadence from hourly to daily, as required by specification sections 9.4 and 10. Startup cleanup remains in place for restart recovery.
- Local verification: unit tests `112 passed`; `python -m compileall -q .` and `git diff --check` passed. Local PostgreSQL integration tests were unavailable because `SUPABASE_TEST_DSN` was unset.
- GitHub Actions run [51918383072](https://github.com/El-Prim1/superbot/actions/runs/51918383072) passed: unit `112 passed`, PostgreSQL integration `124 passed`; no required job was skipped.
- Commit: `e07ae27603fd05b202c1ab145c42dc4b6d5bcf69`. Live Telegram API and production deployment were not exercised.

### Stage 3.1–3.4 — Mafia Assistant migration foundations

- Stage 3.1 records the source behavior contract in `tests/fixtures/mafia_behavior_contract.json`.
- Stage 3.2 migrates Reveal, Lists and Advocate domain logic and application services into `domain/mafia/` and `services/mafia/`. Approved parser invariant: a regex-matched dump with no valid players returns `invalid_dump` and never enters an empty workflow; this supersedes the source-observed `31. over` zero-player success.
- Stage 3.3 adds isolated Mafia UI components under `handlers/mafia/ui/`; it does not add user handlers or a router.
- Stage 3.4 adds a public-API-only FSM activity registry, per-session operation serialization, Mafia middleware and a 24-hour TTL worker. The middleware and worker share one registry. For production integration, install the Mafia middleware exactly once as outer middleware on the root Mafia router's `message` and `callback_query` observers; do not install it on child routers or globally on the Dispatcher. The TTL worker is the approved maintenance exception that directly calls `FSMContext.clear()` while holding the shared session lock; no other direct FSM writes outside middleware may be introduced.
- Stage 3.5 adds isolated Reveal handler and FSM modules. Its router factory remains unregistered; its FSM mutations must be covered by the Stage 3.4 outer middleware.
- Stage 3.6 adds isolated Lists handler and FSM modules. Lists uses the `CreateList` state group recognized by the Stage 3.4 registry, and every FSM mutation must pass through that outer middleware. Empty player-dump results remain `invalid_dump` and cannot enter `table_dump_ready`.
- Stage 3.7 adds an isolated Advocate router and `AdvocateState` workflow for initial numbered lists, text/caption game logs, accumulated exclusions, result rendering and reset. It reuses the Stage 3.2 service/domain and Stage 3.3 UI; it is not registered in `main.py`.
- At Stage 3.7, `create_advocate_router` required and installed a `MafiaFsmMiddleware` instance on its message and callback observers. Stage 3.8 Step 4 must move middleware installation to the root Mafia router exactly once. Advocate debounce tasks wait 0.8 seconds, then dispatch an internal callback through aiogram 3.30.0 `Router.propagate_event`; Step 4 must ensure deferred callbacks propagate through the root Mafia router so FSM access and screen updates pass through its middleware and shared activity registry. Pending tasks are cancelled and awaited on router shutdown and may register with the shared Mafia FSM lifecycle.
- Advocate service update and publish phases are separated. New state changes supersede stale pending generations; unchanged events do not cause duplicate redraws; the final result uses the latest FSM session and accumulated exclusions. The corresponding duplicate-redraw behavior is reflected in the contract fixture.
- Stage 3.7 local verification: unit suite `229 passed`; `python -m compileall -q .`, `git diff --check`, and Mafia Domain/Services import-boundary checks passed. The Advocate handler test file passed three consecutive runs.
- The latest Stage 3.3 commit is `1bf3135781590cea694f9b2cffa472328e106f15`; Stage 3.4 changes are recorded separately in Git history.

## 4. Current state and exact next task

### Repository state after Stage 3.8 Step 2

- Branch: `main`.
- Remote named `master` points to `https://github.com/El-Prim1/superbot.git`; verify the current tracking SHA and worktree before starting another task.
- Reveal, Lists and Advocate have isolated router factories under `handlers/mafia/`; none is registered in `main.py`. No Mafia entry points or module switch have been added.
- ZovBot and Mafia have separate middleware; no middleware is shared across modules. Install one `MafiaFsmMiddleware` instance exactly once on the root Mafia router's `message` and `callback_query` observers; do not install it on child routers or globally on the Dispatcher. That instance and the TTL worker must use the same `MafiaSessionActivityRegistry`. Advocate deferred callbacks must propagate through the root Mafia router and its middleware.
- ZovBot and Mafia routers must be isolated independently of registration order, and one update must not be handled by both modules. User-facing selection/routing by active module is Stage 4 and must not be implemented during Step 4. Preserve `FSMStrategy.USER_IN_CHAT`.
- `MafiaFsmLifecycle` is the sole owner of Mafia FSM-component shutdown, including the TTL worker and Advocate deferred tasks. Module lifecycles remain separate; the application-level shutdown coordinates them and closes shared resources only after required module cleanup completes.

### Stage 3.8 Step 2 — FSM concurrency and lifecycle fixes

- `MafiaSessionActivityRegistry.remove()` can conditionally remove an activity entry by captured session ID. The TTL worker snapshots FSM state/data before clearing; if an event is reserved while `FSMContext.clear()` is awaiting storage, it restores that snapshot and retains activity rather than deleting the session. A failed partial clear is also restored before cleanup continues to other keys.
- Worker shutdown is graceful: it stops the interval wait, allows an active cleanup operation to finish, and awaits it. Direct task cancellation is shielded until the current cleanup has completed.
- `MafiaFsmLifecycle` runs all registered stop callbacks and awaits them before `MafiaFsmStorage.close()` delegates to the underlying aiogram `BaseStorage.close()`. Advocate debounce shutdown and the TTL worker can register with the same lifecycle. The lifecycle adapter is not wired into `main.py` in this step.
- `AdvocateSessionKey` preserves every aiogram 3.30.0 `StorageKey` field: bot, chat, user, thread, business connection, and destiny.
- A repository-wide source search found production FSM writes only in Mafia handlers, Mafia screen helpers, and the approved TTL maintenance worker; no other feature writes data to the same FSM keys. Full TTL `clear()` therefore remains within the approved data scope.
- Local Step 3.8 Step 2 verification: target Mafia FSM/lifecycle/Advocate tests `46 passed`; full unit suite `243 passed`; `python -m compileall -q .`, `git diff --check`, and Mafia Domain/Services import-boundary checks passed. Local PostgreSQL was unavailable because `SUPABASE_TEST_DSN` is unset; CI integration remains required.
- Stage 3.8 Step 2 is complete. Step 3, Runtime Integration Audit, was completed read-only.
- Stage 3.8 is closed without executing Step 4. Runtime Integration is deferred to Stage 4 because ZovBot's group-message and private-callback catch-all handlers overlap Mafia updates, and there is no exclusive update-routing criterion that guarantees ownership independently of router registration order. Defining that criterion belongs to Stage 4; do not add a temporary routing workaround in Step 4.

### Next planned stage: Stage 4 — Module routing and Runtime Integration

Stage 4 is in progress at Step 3.2. Runtime integration must preserve exclusive update routing between ZovBot and Mafia without relying on router registration order, with one-update/one-module handling and existing ZovBot behavior.

Future integration requirements:

- Install one `MafiaFsmMiddleware` instance exactly once on the root Mafia router's `message` and `callback_query` observers. Child routers must not install it again. Advocate deferred callbacks must propagate through the root Mafia router and this middleware.
- `MafiaFsmLifecycle` is the sole owner of Mafia FSM-component shutdown, including the TTL worker and Advocate deferred tasks. Remove Advocate's duplicate router-level shutdown callback registration so each shutdown action has one owner.
- Keep ZovBot and Mafia middleware and module lifecycles separate. The application-level shutdown coordinates both lifecycles; preserve `FSMStrategy.USER_IN_CHAT`.
- Do not add a shared menu, active-module switching, or Mafia user entry points except as explicitly approved Stage 4 scope.

### Stage 4 — Step 3.2 — Runtime integration (in progress)

- Current branch and HEAD at start: `main`, `105eb031d7f6cc2271918755c85ba39977c75ee2`. No commit or push has been made.
- Preserve the two pre-existing untracked Step 3.1 files, `handlers/module_routing.py` and `tests/unit/test_module_routing.py`; they must not be edited or overwritten.
- Runtime wiring is partially implemented: `main.py` now builds a System Router as the sole Dispatcher child, adds preference service wiring and snapshot middleware, and constructs Mafia FSM lifecycle/storage/cleanup components. New router modules are `handlers/system/` and `handlers/mafia/router.py`; `handlers/routing_context.py` holds the private Advocate marker key.
- `handlers/private/handlers.py` no longer registers `/start`; `handlers/mafia/advocate.py` is being migrated to public `Dispatcher.feed_update()` and a reconstructed private callback Message. `MAFIA_FSM_TTL_SECONDS` and its behavior-contract expectation were changed to 20 minutes; the cleanup interval remains 60 seconds.
- aiogram 3.30.0 probe: a synthetic callback with `message=None` does not preserve `business_connection_id`; a synthetic callback with a private Message reconstructed from the source key passes through public `Dispatcher.feed_update()` and matched all six `StorageKey` fields, including `business_connection_id` and `destiny`.
- The user confirmed that private `InaccessibleMessage` callbacks use the existing snapshot path; `message=None` callbacks must not read preference. Minimal runtime probes confirmed exactly one preference read for private `InaccessibleMessage` and none for `message=None`.
- Work stopped while adapting Advocate handler tests to the System → Mafia gate → Mafia root path. The partial changes in `tests/unit/test_mafia_advocate_handlers.py` are not yet validated; `tests/unit/test_shutdown.py` and full routing tests still need updating.
- Continue by finishing routing/Advocate/lifecycle/TTL tests, then run the full unit suite, PostgreSQL integration tests if `SUPABASE_TEST_DSN` is available, `python -m compileall -q .`, `git diff --check`, import-boundary checks, and middleware/shutdown registration checks. Recheck the two protected Step 3.1 file hashes. Do not commit or push.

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
3. Inspect only the components directly required by the next user-approved stage; do not repeat completed audits.
4. Stage 3.8 is closed; do not execute its deferred Step 4. Begin Stage 4 only when explicitly requested.
5. Preserve the root Mafia middleware and shared registry wiring described above; do not attach the same non-reentrant middleware twice in a route path.
6. Preserve the architecture and constraints documented above; do not reopen completed decisions without concrete evidence of a defect.

## Information not verified

- Render deployment files/settings were not present in the repository file inventory; Render is the approved target from the Stage 2.8 specification, but deployment compatibility has not been checked or deployed.
- The original ZovBot and Mafia Assistant source repositories are not present in this repository tree; this document records migrated behavior and approved requirements available in the project and handoff inputs.
- Local PostgreSQL integration tests remain unavailable because `SUPABASE_TEST_DSN` is unset; consult the relevant GitHub Actions run for the latest PostgreSQL result.
