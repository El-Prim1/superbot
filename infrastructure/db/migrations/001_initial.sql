-- Migration 001_initial: Initial SuperBot schema
-- Shared groups table + ZovBot entities (adapted from SQLite to PostgreSQL).
--
-- schema_migrations is owned by the migration runner (infrastructure/db/migrate.py)
-- and is NOT created here.

-- Shared groups table (one row per Telegram group)
CREATE TABLE groups (
    group_id    BIGINT PRIMARY KEY,
    created_at  BIGINT NOT NULL
);

-- Seven ZovBot entities (Telegram IDs as BIGINT)

CREATE TABLE users (
    chat_id      BIGINT NOT NULL,
    user_id      BIGINT NOT NULL,
    username     TEXT,
    first_name   TEXT NOT NULL,
    last_seen    BIGINT NOT NULL,
    mode         TEXT NOT NULL DEFAULT 'both',
    muted_until  BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id),
    CHECK (mode IN ('both','dm_only','chat_only'))
);

CREATE TABLE global_mutes (
    user_id      BIGINT PRIMARY KEY,
    muted_until  BIGINT NOT NULL
);

CREATE TABLE global_mute_chat_exceptions (
    user_id  BIGINT NOT NULL,
    chat_id  BIGINT NOT NULL,
    PRIMARY KEY (user_id, chat_id)
);

CREATE TABLE dm_users (
    user_id      BIGINT PRIMARY KEY,
    dm_enabled   BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE convene_cooldown (
    chat_id          BIGINT PRIMARY KEY,
    last_convene_at  BIGINT NOT NULL
);

CREATE TABLE convene_state (
    chat_id     BIGINT PRIMARY KEY,
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    stopped     BOOLEAN NOT NULL DEFAULT FALSE,
    started_at  BIGINT NOT NULL
);

CREATE TABLE global_mute_pins (
    user_id      BIGINT PRIMARY KEY,
    chat_id      BIGINT NOT NULL,
    message_id   BIGINT NOT NULL,
    muted_until  BIGINT NOT NULL
);

-- Separate index on users.chat_id (per requirement)
CREATE INDEX idx_users_chat_id ON users(chat_id);
