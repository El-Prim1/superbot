import time

import pytest

from infrastructure.db.repositories import add_or_update_user, remove_user
from tests.integration.test_schema import clean_db, pg_pool  # noqa: F401


async def test_add_or_update_user_create_and_conflict(clean_db):
    """Create a user, then re-add it (ON CONFLICT) with non-standard
    mode/muted_until and verify those persisted values are preserved while
    username/first_name/last_seen are updated."""
    pool = clean_db

    before_first = int(time.time())
    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )

    row = await pool.fetchrow(
        """
        SELECT chat_id, user_id, username, first_name, mode, muted_until, last_seen
        FROM users WHERE chat_id = $1 AND user_id = $2
        """,
        100,
        42,
    )
    assert row is not None
    assert row["chat_id"] == 100
    assert row["user_id"] == 42
    assert row["username"] == "alice"
    assert row["first_name"] == "Alice"
    assert row["mode"] == "both"
    assert row["muted_until"] == 0
    assert abs(row["last_seen"] - before_first) <= 2, "last_seen must be ~current time on create"

    await pool.execute(
        "UPDATE users SET mode = 'dm_only', muted_until = 12345 "
        "WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )

    before_second = int(time.time())
    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice_v2", first_name="Alice V2"
    )

    row = await pool.fetchrow(
        """
        SELECT username, first_name, mode, muted_until, last_seen
        FROM users WHERE chat_id = $1 AND user_id = $2
        """,
        100,
        42,
    )
    assert row is not None
    assert row["mode"] == "dm_only", "mode must be preserved on conflict"
    assert row["muted_until"] == 12345, "muted_until must be preserved on conflict"
    assert row["username"] == "alice_v2"
    assert row["first_name"] == "Alice V2"
    assert abs(row["last_seen"] - before_second) <= 5, "last_seen must be ~current time on upsert"

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2", 100, 42
    )
    assert count == 1, "upsert must not create a duplicate row"


async def test_add_or_update_user_username_none(clean_db):
    """username=None must be stored as SQL NULL."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=200, user_id=99, username=None, first_name="NoName"
    )

    row = await pool.fetchrow(
        "SELECT username, first_name, mode, muted_until FROM users "
        "WHERE chat_id = $1 AND user_id = $2",
        200,
        99,
    )
    assert row is not None
    assert row["username"] is None
    assert row["first_name"] == "NoName"
    assert row["mode"] == "both"
    assert row["muted_until"] == 0


async def test_remove_user_existing(clean_db):
    """remove_user must delete an existing users row."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    count_before = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2", 100, 42
    )
    assert count_before == 1

    await remove_user(pool, chat_id=100, user_id=42)

    count_after = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2", 100, 42
    )
    assert count_after == 0, "remove_user must delete the row"


async def test_remove_user_nonexistent(clean_db):
    """remove_user for a missing user must be a silent no-op (idempotent)."""
    pool = clean_db

    await remove_user(pool, chat_id=999, user_id=999)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2", 999, 999
    )
    assert count == 0


async def test_remove_user_other_rows_unaffected(clean_db):
    """remove_user must delete only the targeted (chat_id, user_id) row."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await add_or_update_user(
        pool, chat_id=100, user_id=43, username="bob", first_name="Bob"
    )
    await add_or_update_user(
        pool, chat_id=200, user_id=42, username="alice2", first_name="Alice Two"
    )

    await remove_user(pool, chat_id=100, user_id=42)

    remaining = await pool.fetch(
        "SELECT chat_id, user_id, username FROM users ORDER BY chat_id, user_id"
    )
    assert [(r["chat_id"], r["user_id"], r["username"]) for r in remaining] == [
        (100, 43, "bob"),
        (200, 42, "alice2"),
    ], "only the targeted row must be removed"
