# Mafia Assistant Bot - Exploration Plan

## Project Overview

A Telegram bot for the game "Mafia" (Werewolf) with three main features:

1. **Reveal** - Generate role revelation templates (sheriff, doctor, mistress, homeless)
2. **Advocate** - Filter potential mafia from player lists based on game logs
3. **Lists** - Create player lists with role assignments

## Architecture

- **Framework**: aiogram 3.x with FSM (Finite State Machine) for workflow management
- **Storage**: MemoryStorage (no built-in TTL, requires periodic cleanup)
- **Entry point**: `main.py` - starts web server + bot polling
- **Handlers**: `handlers/` - message/callback handlers grouped by feature
- **Modules**: `modules/` - business logic (advocate, lists, reveal)
- **Utils**: `utils/` - shared utilities (keyboards, single screen, table dump)

## Key Components

- `main.py:29-43` - Fake HTTP server for Render health checks
- `main.py:46-66` - FSM cleanup task for stale sessions
- `main.py:83` - LastActivityMiddleware for tracking session activity
- `modules/advocate/logic.py:22-34` - Per-session locks to prevent race conditions
- `modules/lists/logic.py:24-118` - Forwarded message processing and role assignment
- `modules/reveal/logic.py:15-83` - Sheriff option generation and template selection

## Technical Notes

- Uses `aiogram.fsm.state` StatesGroup for FSM states
- `AutoDeleteInputMiddleware` deletes user messages after processing
- `send_or_edit_screen` utility implements single-screen pattern with navigation history
- DUMP_PATTERN regex parses "1. Имя" format tables
- Normalization in `advocate/advo_module.py` handles unicode, diacritics, punctuation

## Potential Improvements

1. **Storage migration**: Consider Redis storage instead of MemoryStorage to avoid TTL issues and enable distributed deployment
2. **Test coverage**: No test files found in mafia-assistant-bot (tests exist in ZovBot project)
3. **Session management**: The `fsm_cleanup_task` accesses `dp.storage.storage` internally - may need refinement if storage API changes
4. **Middleware consistency**: `AutoDeleteInputMiddleware` applied to some routers but not others

## Open Questions

- Would you like me to plan specific improvements, refactoring, or new features?
- Should I focus on storage migration, test addition, or existing code refactoring?