import time

import pytest

from infrastructure.db.repositories import add_or_update_user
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