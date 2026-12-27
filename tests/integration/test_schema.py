import asyncio
import os
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest

from infrastructure.db.migrate import run_migrations

# DSN MUST be explicitly provided via SUPABASE_TEST_DSN environment variable.
# Fallback to localhost or any other DSN is strictly prohibited — it would risk
# connecting to a real production database or a shared environment.
if "SUPABASE_TEST_DSN" not in os.environ:
    raise RuntimeError(
        "SUPABASE_TEST_DSN environment variable is required for integration tests"
    )
PG_DSN = os.environ["SUPABASE_TEST_DSN"]

EXPECTED_TEST_DB = "supertest"

EXPECTED_TABLES = {
    "groups",
    "users",
    "global_mutes",
    "global_mute_chat_exceptions",
    "dm_users",
    "convene_cooldown",
    "convene_state",
    "global_mute_pins",
    "global_mute_unpin_operations",
    "user_module_preferences",
    "schema_migrations",
}

EXPECTED_COLUMNS = {
    "groups": {
        "group_id": "bigint",
        "created_at": "bigint",
        "departed_at": "bigint",
    },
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
        "run_id": "text",
        "active": "boolean",
        "stopped": "boolean",
        "started_at": "bigint",
        "updated_at": "bigint",
    },
    "global_mute_pins": {
        "user_id": "bigint",
        "chat_id": "bigint",
        "message_id": "bigint",
        "muted_until": "bigint",
        "operation_id": "text",
    },
    "global_mute_unpin_operations": {
        "operation_id": "text",
        "user_id": "bigint",
        "chat_id": "bigint",
        "message_id": "bigint",
        "muted_until": "bigint",
        "next_attempt_at": "bigint",
        "created_at": "bigint",
        "status": "text",
        "processing_at": "bigint",
        "attempt_count": "integer",
        "last_error": "text",
        "failed_at": "bigint",
    },
    "user_module_preferences": {
        "user_id": "bigint",
        "active_module": "text",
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
    "global_mute_unpin_operations": ["operation_id"],
    "user_module_preferences": ["user_id"],
    "schema_migrations": ["version"],
}

EXPECTED_INDEXES = {
    "users": ["idx_users_chat_id"],
    "groups": ["groups_departed_at_idx"],
}


@pytest.fixture
async def pg_pool():
    """Create a pool using the explicitly-required SUPABASE_TEST_DSN.

    The DSN must point to a dedicated test database (not production Supabase).
    Caller is responsible for ensuring test isolation; the fixture tears down
    tables after the test completes.
    """
    pool = await asyncpg.create_pool(PG_DSN, min_size=1, max_size=5)
    try:
        await _drop_all_tables_if_test_db(pool)
        yield pool
    finally:
        await pool.close()


@pytest.fixture
async def clean_db(pg_pool):
    """Provide a pool with migrations already applied."""
    await run_migrations(pg_pool)
    async with pg_pool.acquire() as conn:
        await conn.executemany(
            "INSERT INTO groups (group_id, created_at) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            [(group_id, 1) for group_id in (100, 200, 300, 400, 999)],
        )
    yield pg_pool


async def _drop_all_tables_if_test_db(pool):
    """Drop all test tables only if the connected database is the test database.

    Verifies via current_database() that the connection targets the explicitly
    defined test database ('supertest') before performing destructive cleanup.
    """
    async with pool.acquire() as conn:
        db_name = await conn.fetchval("SELECT current_database()")
    if db_name != EXPECTED_TEST_DB:
        raise RuntimeError(
            f"Refusing destructive cleanup: connected to database '{db_name}', expected '{EXPECTED_TEST_DB}'"
        )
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
    async def test_all_tables_exist(self, clean_db):
        async with clean_db.acquire() as conn:
            tables = await _tables(conn)
        assert EXPECTED_TABLES.issubset(tables), f"Missing tables: {EXPECTED_TABLES - tables}"

    async def test_all_columns_and_types(self, clean_db):
        async with clean_db.acquire() as conn:
            for table, expected_cols in EXPECTED_COLUMNS.items():
                actual_cols = await _columns(conn, table)
                for col, expected_type in expected_cols.items():
                    assert col in actual_cols, f"{table}.{col} missing"
                    assert actual_cols[col] == expected_type, (
                        f"{table}.{col} expected {expected_type}, got {actual_cols[col]}"
                    )

    async def test_primary_keys(self, clean_db):
        async with clean_db.acquire() as conn:
            for table, expected_pk in PRIMARY_KEYS.items():
                actual_pk = await _primary_keys(conn, table)
                assert actual_pk == expected_pk, (
                    f"{table} primary keys expected {expected_pk}, got {actual_pk}"
                )

    async def test_indexes(self, clean_db):
        async with clean_db.acquire() as conn:
            for table, expected_indexes in EXPECTED_INDEXES.items():
                actual_indexes = await _indexes(conn, table)
                for idx in expected_indexes:
                    assert idx in actual_indexes, f"Index {idx} missing on {table}"

    async def test_boolean_columns(self, clean_db):
        async with clean_db.acquire() as conn:
            cols = await _columns(conn, "dm_users")
            assert cols["dm_enabled"] == "boolean"
            cols = await _columns(conn, "convene_state")
            assert cols["active"] == "boolean"
            assert cols["stopped"] == "boolean"

    async def test_mode_check_constraint(self, clean_db):
        async with clean_db.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT conname, pg_get_constraintdef(oid)
                FROM pg_constraint
                WHERE conrelid = 'users'::regclass AND contype = 'c'
                """
            )
            found = any("mode" in r["pg_get_constraintdef"] for r in rows)
            assert found, "users.mode CHECK constraint missing"

    async def test_module_preference_check_constraint(self, clean_db):
        async with clean_db.acquire() as conn:
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    """
                    INSERT INTO user_module_preferences (user_id, active_module)
                    VALUES (42, 'unknown')
                    """
                )

    async def test_module_preference_active_module_is_not_nullable(self, clean_db):
        async with clean_db.acquire() as conn:
            is_nullable = await conn.fetchval(
                """
                SELECT is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'user_module_preferences'
                  AND column_name = 'active_module'
                """
            )
        assert is_nullable == "NO"

    async def test_convene_group_foreign_keys(self, clean_db):
        async with clean_db.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT conname, conrelid::regclass::text AS table_name,
                       confrelid::regclass::text AS referenced_table
                FROM pg_constraint
                WHERE conname IN (
                    'convene_state_groups_fk',
                    'convene_cooldown_groups_fk'
                )
                """
            )
        assert {
            (row["table_name"], row["referenced_table"])
            for row in rows
        } == {
            ("convene_state", "groups"),
            ("convene_cooldown", "groups"),
        }


class TestMigrations:
    async def test_user_module_preferences_migration_applies_to_existing_schema(
        self, pg_pool
    ):
        migration_dir = (
            Path(__file__).parents[2] / "infrastructure" / "db" / "migrations"
        )
        async with pg_pool.acquire() as conn:
            await conn.execute(
                "CREATE TABLE schema_migrations (version VARCHAR(64) PRIMARY KEY)"
            )
            for migration_file in sorted(migration_dir.glob("*.sql")):
                if migration_file.stem == "006_user_module_preferences":
                    break
                await conn.execute(migration_file.read_text(encoding="utf-8"))
                await conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES ($1)",
                    migration_file.stem,
                )

        await run_migrations(pg_pool)
        async with pg_pool.acquire() as conn:
            assert await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'public'
                      AND table_name = 'user_module_preferences'
                )
                """
            )
            assert await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM schema_migrations
                    WHERE version = '006_user_module_preferences'
                )
                """
            )

    async def test_pin_operation_migration_backfills_legacy_rows(self, pg_pool):
        async with pg_pool.acquire() as conn:
            await conn.execute(
                "CREATE TABLE schema_migrations (version VARCHAR(64) PRIMARY KEY)"
            )
            for version in ("001_initial", "002_convene_state"):
                sql = (
                    Path(__file__).parents[2]
                    / "infrastructure"
                    / "db"
                    / "migrations"
                    / f"{version}.sql"
                ).read_text(encoding="utf-8")
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES ($1)", version
                )
            await conn.execute(
                """
                INSERT INTO global_mute_pins (user_id, chat_id, message_id, muted_until)
                VALUES (42, 100, 1234, 5000)
                """
            )
            migration = (
                Path(__file__).parents[2]
                / "infrastructure"
                / "db"
                / "migrations"
                / "003_global_mute_unpin_operations.sql"
            ).read_text(encoding="utf-8")
            await conn.execute(migration)
            row = await conn.fetchrow(
                """
                SELECT p.operation_id, o.chat_id, o.message_id, o.muted_until
                FROM global_mute_pins p
                JOIN global_mute_unpin_operations o
                  ON o.operation_id = p.operation_id
                WHERE p.user_id = 42
                """
            )

        assert dict(row) == {
            "operation_id": "legacy:42",
            "chat_id": 100,
            "message_id": 1234,
            "muted_until": 5000,
        }

    async def test_migration_records_version(self, clean_db):
        async with clean_db.acquire() as conn:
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


class TestDbProtection:
    async def test_refuses_cleanup_on_wrong_database(self):
        """Destructive cleanup must refuse when DB name != supertest."""
        class _WrongDbConn:
            async def fetchval(self, query):
                return "postgres"

            async def execute(self, *args, **kwargs):
                raise AssertionError("DROP commands must not run on wrong DB")

        class _WrongDbAcquireCM:
            async def __aenter__(self):
                return _WrongDbConn()

            async def __aexit__(self, *args):
                return None

        class _WrongDbPool:
            def acquire(self):
                return _WrongDbAcquireCM()

        with pytest.raises(RuntimeError, match="Refusing destructive cleanup"):
            await _drop_all_tables_if_test_db(_WrongDbPool())


def test_missing_supabase_test_dsn():
    """Integration module must fail without SUPABASE_TEST_DSN env var."""
    env = {k: v for k, v in os.environ.items() if k != "SUPABASE_TEST_DSN"}
    project_root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    code = "import tests.integration.test_schema"
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        cwd=project_root,
    )
    assert result.returncode != 0
    assert "SUPABASE_TEST_DSN" in result.stderr
