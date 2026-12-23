from pathlib import Path

import asyncpg

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# Advisory lock key serialising concurrent migration runs.
# Held for the duration of each migration transaction; released on commit/rollback.
_ADVISORY_LOCK_KEY = 421112345


async def _ensure_schema_migrations_table(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version VARCHAR(64) PRIMARY KEY
        )
        """
    )


async def _applied_versions(conn: asyncpg.Connection) -> set[str]:
    rows = await conn.fetch("SELECT version FROM schema_migrations")
    return {row["version"] for row in rows}


def _list_migration_files() -> list[Path]:
    if not MIGRATIONS_DIR.exists():
        return []
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


async def run_migrations(pool: asyncpg.Pool) -> None:
    """Apply unapplied migrations in filename order.

    Each migration's schema changes and its version record are executed inside
    a single transaction, isolated from other migrations.  A PostgreSQL advisory
    transaction lock serialises concurrent processes for the same migration.
    On failure the migration's transaction rolls back and no version is
    recorded; earlier migrations stay applied.  Repeated execution is a no-op.
    """
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _ADVISORY_LOCK_KEY)
            await _ensure_schema_migrations_table(conn)

    for migration_file in _list_migration_files():
        version = migration_file.stem
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _ADVISORY_LOCK_KEY)
                applied = await _applied_versions(conn)
                if version in applied:
                    continue
                sql = migration_file.read_text(encoding="utf-8")
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES ($1)", version
                )
