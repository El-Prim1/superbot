import asyncio
import os
from pathlib import Path

import asyncpg
import pytest

from infrastructure.db.migrate import run_migrations

# Dedicated PostgreSQL service container in CI. Never production Supabase.
PG_DSN = os.environ.get(
    "SUPABASE_TEST_DSN",
    "postgresql://postgres:postgres@localhost:5432/postgres",
)

EXPECTED_TABLES = {
    "groups",
    "users",
    "global_mutes",
    "global_mute_chat_exceptions",
    "dm_users",
    "convene_cooldown",
    "convene_state",
    "global_mute_pins",
    "schema_migrations",
}

EXPECTED_COLUMNS = {
    "groups": {"group_id": "bigint", "created_at": "bigint"},
    "users": {
        "chat_id": "bigint",
        "user_id": "bigint",
        "username": "text",
        "first_name": "text",
        "last_seen": "bigint",
        "mode": "text",
        "muted_until": "bigint",
    },
    "global_mutes": {"user_id": "bigint", "muted_until": "bigint"},
    "global_mute_chat_exceptions": {"user_id": "bigint", "chat_id": "bigint"},
    "dm_users": {"user_id": "bigint", "dm_enabled": "boolean"},
    "convene_cooldown": {"chat_id": "bigint", "last_convene_at": "bigint"},
    "convene_state": {
        "chat_id": "bigint",
        "active": "boolean",
        "stopped": "boolean",
        "started_at": "bigint",
    },
    "global_mute_pins": {
        "user_id": "bigint",
        "chat_id": "bigint",
        "message_id": "bigint",
        "muted_until": "bigint",
    },
    "schema_migrations": {"version": "character varying"},
}

PRIMARY_KEYS = {
    "groups": ["group_id"],
    "users": ["chat_id", "user_id"],
    "global_mutes": ["user_id"],
    "global_mute_chat_exceptions": ["user_id", "chat_id"],
    "dm_users": ["user_id"],
    "convene_cooldown": ["chat_id"],
    "convene_state": ["chat_id"],
    "global_mute_pins": ["user_id"],
    "schema_migrations": ["version"],
}

EXPECTED_INDEXES = {"users": ["idx_users_chat_id"]}


@pytest.fixture
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
async def pg_pool():
    pool = await asyncpg.create_pool(PG_DSN, min_size=1, max_size=5)
    try:
        await _drop_all_tables(pool)
        yield pool
    finally:
        await pool.close()


async def _drop_all_tables(pool):
    async with pool.acquire() as conn:
        await conn.execute("DROP INDEX IF EXISTS idx_users_chat_id")
        for table in reversed(list(EXPECTED_TABLES)):
            await conn.execute(f'DROP TABLE IF EXISTS "{table}" CASCADE')


async def _tables(conn):
    rows = await conn.fetch(
        "SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname = 'public'"
    )
    return {row["tablename"] for row in rows}


async def _columns(conn, table):
    rows = await conn.fetch(
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
        """,
        table,
    )
    return {row["column_name"]: row["data_type"] for row in rows}


async def _primary_keys(conn, table):
    rows = await conn.fetch(
        """
        SELECT a.attname
        FROM pg_index i
        JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
        WHERE i.indrelid = $1::regclass AND i.indisprimary
        ORDER BY a.attnum
        """,
        table,
    )
    return [row["attname"] for row in rows]


async def _indexes(conn, table):
    rows = await conn.fetch(
        """
        SELECT indexname
        FROM pg_indexes
        WHERE schemaname = 'public' AND tablename = $1
        ORDER BY indexname
        """,
        table,
    )
    return [row["indexname"] for row in rows]


class TestSchemaCreation:
    async def test_all_tables_exist(self, pg_pool):
        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            tables = await _tables(conn)
        assert EXPECTED_TABLES.issubset(tables), f"Missing tables: {EXPECTED_TABLES - tables}"

    async def test_all_columns_and_types(self, pg_pool):
        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            for table, expected_cols in EXPECTED_COLUMNS.items():
                actual_cols = await _columns(conn, table)
                for col, expected_type in expected_cols.items():
                    assert col in actual_cols, f"{table}.{col} missing"
                    assert actual_cols[col] == expected_type, (
                        f"{table}.{col} expected {expected_type}, got {actual_cols[col]}"
                    )

    async def test_primary_keys(self, pg_pool):
        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            for table, expected_pk in PRIMARY_KEYS.items():
                actual_pk = await _primary_keys(conn, table)
                assert actual_pk == expected_pk, (
                    f"{table} primary keys expected {expected_pk}, got {actual_pk}"
                )

    async def test_indexes(self, pg_pool):
        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            for table, expected_indexes in EXPECTED_INDEXES.items():
                actual_indexes = await _indexes(conn, table)
                for idx in expected_indexes:
                    assert idx in actual_indexes, f"Index {idx} missing on {table}"

    async def test_boolean_columns(self, pg_pool):
        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            cols = await _columns(conn, "dm_users")
            assert cols["dm_enabled"] == "boolean"
            cols = await _columns(conn, "convene_state")
            assert cols["active"] == "boolean"
            assert cols["stopped"] == "boolean"

    async def test_mode_check_constraint(self, pg_pool):
        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT conname, pg_get_constraintdef(oid)
                FROM pg_constraint
                WHERE conrelid = 'users'::regclass AND contype = 'c'
                """
            )
            found = any("mode" in r["pg_get_constraintdef"] for r in rows)
            assert found, "users.mode CHECK constraint missing"


class TestMigrations:
    async def test_migration_records_version(self, pg_pool):
        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            rows = await conn.fetch("SELECT version FROM schema_migrations ORDER BY version")
            versions = {row["version"] for row in rows}
            assert "001_initial" in versions

    async def test_repeated_execution_is_noop(self, pg_pool):
        await run_migrations(pg_pool)
        await run_migrations(pg_pool)  # second run must not error or duplicate
        async with pg_pool.acquire() as conn:
            rows = await conn.fetch("SELECT version FROM schema_migrations")
            versions = [row["version"] for row in rows]
            assert versions.count("001_initial") == 1

    async def test_failed_migration_not_recorded(self, pg_pool):
        bad = None
        try:
            bad = Path("infrastructure/db/migrations/999_broken.sql")
            bad.write_text("SELECT * FROM definitely_missing_table_xyz;", encoding="utf-8")

            with pytest.raises(Exception):
                await run_migrations(pg_pool)

            async with pg_pool.acquire() as conn:
                rows = await conn.fetch("SELECT version FROM schema_migrations")
                versions = {row["version"] for row in rows}
                assert "001_initial" in versions
                assert "999_broken" not in versions
        finally:
            if bad and bad.exists():
                bad.unlink()


class TestConcurrency:
    async def test_concurrent_runs_serialize(self, pg_pool):
        await asyncio.gather(run_migrations(pg_pool), run_migrations(pg_pool))
        async with pg_pool.acquire() as conn:
            rows = await conn.fetch("SELECT version FROM schema_migrations")
            versions = [row["version"] for row in rows]
            assert versions.count("001_initial") == 1
