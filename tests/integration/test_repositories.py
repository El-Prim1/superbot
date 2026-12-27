import asyncio
import time

import pytest

from infrastructure.db.repositories import (
    add_or_update_user,
    ensure_group,
    mark_group_departed,
    restore_group,
    cleanup_expired_groups,
    GROUP_RETENTION_SECONDS,
    remove_user,
    remove_chat,
    get_users_for_chat,
    get_user_chats,
    get_user_count,
    set_user_mode,
    get_user_mode,
    get_active_module,
    set_active_module,
    set_global_mute,
    get_global_mute,
    clear_global_mute,
    clear_global_mute_for_chat,
    remove_global_mute_for_chat,
    is_global_mute_cleared_for_chat,
    set_global_mute_pin,
    get_global_mute_pin,
    get_pending_global_mute_pins,
    delete_global_mute_pin,
    create_global_mute_unpin_operation,
    create_global_mute_unpin_operation_for_user,
    delete_pending_global_mute_unpin_operation,
    get_global_mute_unpin_operation,
    get_pending_global_mute_unpin_operations,
    get_pending_global_mute_unpin_operations_for_user,
    update_global_mute_unpin_next_attempt,
    claim_global_mute_unpin_operation,
    recover_expired_global_mute_unpin_operations,
    return_global_mute_unpin_operation_to_pending,
    complete_global_mute_unpin_operation,
    fail_global_mute_unpin_operation,
    get_current_global_mute_pin,
    add_dm_user,
    get_dm_user_ids,
    get_convene_cooldown,
    set_convene_cooldown,
    get_convene_state,
    set_convene_state,
    update_convene_state,
    set_mute,
    get_mute,
    clear_mute,
    migrate_chat_id,
)
from tests.integration.test_schema import clean_db, pg_pool  # noqa: F401


async def test_active_module_defaults_to_zovbot(clean_db):
    assert await get_active_module(clean_db, user_id=71001) == "zovbot"


async def test_active_module_can_be_saved_for_both_modules(clean_db):
    await set_active_module(clean_db, user_id=71002, active_module="mafia")
    assert await get_active_module(clean_db, user_id=71002) == "mafia"

    await set_active_module(clean_db, user_id=71003, active_module="zovbot")
    assert await get_active_module(clean_db, user_id=71003) == "zovbot"


async def test_active_module_upsert_updates_and_is_idempotent(clean_db):
    user_id = 71004
    await set_active_module(clean_db, user_id, "mafia")
    await set_active_module(clean_db, user_id, "mafia")
    assert await get_active_module(clean_db, user_id) == "mafia"

    await set_active_module(clean_db, user_id, "zovbot")
    assert await get_active_module(clean_db, user_id) == "zovbot"
    assert await clean_db.fetchval(
        "SELECT count(*) FROM user_module_preferences WHERE user_id = $1",
        user_id,
    ) == 1


async def test_active_module_preferences_are_independent_per_user(clean_db):
    await set_active_module(clean_db, 71005, "mafia")
    await set_active_module(clean_db, 71006, "zovbot")

    assert await get_active_module(clean_db, 71005) == "mafia"
    assert await get_active_module(clean_db, 71006) == "zovbot"


async def test_concurrent_active_module_upserts_keep_one_valid_preference(clean_db):
    user_id = 71007
    await asyncio.gather(
        *(
            set_active_module(clean_db, user_id, module)
            for module in ("mafia", "zovbot") * 10
        )
    )

    assert await get_active_module(clean_db, user_id) in {"zovbot", "mafia"}
    assert await clean_db.fetchval(
        "SELECT count(*) FROM user_module_preferences WHERE user_id = $1",
        user_id,
    ) == 1


async def test_ensure_group_is_idempotent(clean_db):
    pool = clean_db

    await ensure_group(pool, 12345)
    await ensure_group(pool, 12345)

    rows = await pool.fetch(
        "SELECT group_id FROM groups WHERE group_id = $1", 12345
    )
    assert [row["group_id"] for row in rows] == [12345]


async def test_group_retention_is_idempotent_and_return_restores_group(clean_db):
    pool = clean_db
    chat_id = 501

    await ensure_group(pool, chat_id)
    assert await mark_group_departed(pool, chat_id, now=100)
    assert await mark_group_departed(pool, chat_id, now=200)

    async with pool.acquire() as conn:
        departed_at = await conn.fetchval(
            "SELECT departed_at FROM groups WHERE group_id = $1", chat_id
        )
    assert departed_at == 100

    await restore_group(pool, chat_id, now=300)
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT departed_at, created_at FROM groups WHERE group_id = $1",
            chat_id,
        )
    assert row["departed_at"] is None
    assert row["created_at"] != 300
    assert await cleanup_expired_groups(
        pool, now=100 + GROUP_RETENTION_SECONDS
    ) == 0


async def test_group_cleanup_removes_all_group_rows_but_preserves_global_and_unpin_data(
    clean_db,
):
    pool = clean_db
    chat_id = 502
    user_id = 9002
    now = 10_000_000

    await ensure_group(pool, chat_id)
    await add_or_update_user(pool, chat_id, user_id, "member", "Member")
    await set_global_mute(pool, user_id, now + 1000)
    await clear_global_mute_for_chat(pool, user_id, chat_id)
    await add_dm_user(pool, user_id)
    await set_global_mute_pin(
        pool, user_id, chat_id, 7002, now + 1000, operation_id="retention-unpin"
    )
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO convene_cooldown (chat_id, last_convene_at)
            VALUES ($1, $2)
            """,
            chat_id,
            now,
        )
        await conn.execute(
            """
            INSERT INTO convene_state (
                chat_id, run_id, active, stopped, started_at, updated_at
            ) VALUES ($1, 'retention-run', TRUE, FALSE, $2, $2)
            """,
            chat_id,
            now,
        )
    await mark_group_departed(
        pool, chat_id, now=now - GROUP_RETENTION_SECONDS
    )

    assert await cleanup_expired_groups(pool, now=now) == 1
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT count(*) FROM groups WHERE group_id = $1", chat_id
        ) == 0
        for table in (
            "users",
            "global_mute_chat_exceptions",
            "convene_cooldown",
            "convene_state",
        ):
            assert await conn.fetchval(
                f"SELECT count(*) FROM {table} WHERE chat_id = $1", chat_id
            ) == 0
        assert await conn.fetchval(
            "SELECT muted_until FROM global_mutes WHERE user_id = $1", user_id
        ) == now + 1000
        assert await conn.fetchval(
            "SELECT dm_enabled FROM dm_users WHERE user_id = $1", user_id
        ) is True
        assert await conn.fetchval(
            "SELECT count(*) FROM global_mute_pins WHERE user_id = $1", user_id
        ) == 1
        assert await conn.fetchval(
            """
            SELECT count(*) FROM global_mute_unpin_operations
            WHERE operation_id = 'retention-unpin' AND status = 'pending'
            """
        ) == 1


async def test_cleanup_does_not_delete_active_group(clean_db):
    pool = clean_db
    chat_id = 503
    await ensure_group(pool, chat_id)

    assert await cleanup_expired_groups(
        pool, now=GROUP_RETENTION_SECONDS * 2
    ) == 0
    assert await pool.fetchval(
        "SELECT count(*) FROM groups WHERE group_id = $1", chat_id
    ) == 1


async def _wait_for_lock_wait(pool, *, query_contains):
    for _ in range(300):
        async with pool.acquire() as conn:
            waiting = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_stat_activity
                    WHERE pid <> pg_backend_pid()
                      AND wait_event_type = 'Lock'
                  AND position($1 in query) > 0
                )
                """,
                query_contains,
            )
        if waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Expected PostgreSQL operation to wait on a lock")


async def _install_group_lock_gate(pool, trigger_event, chat_id, lock_key):
    async with pool.acquire() as conn:
        await conn.execute(
            f"""
            CREATE FUNCTION group_retention_test_gate() RETURNS trigger AS $$
            BEGIN
                IF OLD.group_id = {chat_id} THEN
                    PERFORM pg_advisory_xact_lock({lock_key});
                END IF;
                IF TG_OP = 'DELETE' THEN
                    RETURN OLD;
                END IF;
                RETURN NEW;
            END;
            $$ LANGUAGE plpgsql
            """
        )
        await conn.execute(
            f"""
            CREATE TRIGGER group_retention_test_gate_trigger
            BEFORE {trigger_event} ON groups
            FOR EACH ROW EXECUTE FUNCTION group_retention_test_gate()
            """
        )


async def _remove_group_lock_gate(pool):
    async with pool.acquire() as conn:
        await conn.execute(
            "DROP TRIGGER IF EXISTS group_retention_test_gate_trigger ON groups"
        )
        await conn.execute(
            "DROP FUNCTION IF EXISTS group_retention_test_gate()"
        )


async def test_concurrent_return_commits_before_cleanup_and_protects_group(clean_db):
    pool = clean_db
    chat_id = 504
    user_id = 9004
    now = 20_000_000
    lock_key = 830_504

    await ensure_group(pool, chat_id)
    await add_or_update_user(pool, chat_id, user_id, None, "Member")
    await mark_group_departed(
        pool, chat_id, now=now - GROUP_RETENTION_SECONDS
    )
    await _install_group_lock_gate(pool, "UPDATE", chat_id, lock_key)

    gate_conn = await pool.acquire()
    restore_task = cleanup_task = None
    try:
        await gate_conn.execute("SELECT pg_advisory_lock($1)", lock_key)
        restore_task = asyncio.create_task(restore_group(pool, chat_id, now=now))
        await _wait_for_lock_wait(pool, query_contains="INSERT INTO groups")
        cleanup_task = asyncio.create_task(cleanup_expired_groups(pool, now=now))
        await _wait_for_lock_wait(pool, query_contains="FOR UPDATE")
        await gate_conn.execute("SELECT pg_advisory_unlock($1)", lock_key)

        await restore_task
        assert await cleanup_task == 0
    finally:
        await gate_conn.execute("SELECT pg_advisory_unlock($1)", lock_key)
        await pool.release(gate_conn)
        for task in (restore_task, cleanup_task):
            if task is not None and not task.done():
                await asyncio.gather(task, return_exceptions=True)
        await _remove_group_lock_gate(pool)

    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT departed_at FROM groups WHERE group_id = $1", chat_id
        ) is None
        assert await conn.fetchval(
            "SELECT count(*) FROM users WHERE chat_id = $1 AND user_id = $2",
            chat_id,
            user_id,
        ) == 1


async def test_concurrent_cleanup_deletes_first_then_return_recreates_group(clean_db):
    pool = clean_db
    chat_id = 505
    user_id = 9005
    now = 30_000_000
    lock_key = 830_505

    await ensure_group(pool, chat_id)
    await add_or_update_user(pool, chat_id, user_id, None, "Member")
    await mark_group_departed(
        pool, chat_id, now=now - GROUP_RETENTION_SECONDS
    )
    await _install_group_lock_gate(pool, "DELETE", chat_id, lock_key)

    gate_conn = await pool.acquire()
    cleanup_task = restore_task = None
    try:
        await gate_conn.execute("SELECT pg_advisory_lock($1)", lock_key)
        cleanup_task = asyncio.create_task(cleanup_expired_groups(pool, now=now))
        await _wait_for_lock_wait(pool, query_contains="DELETE FROM groups")
        restore_task = asyncio.create_task(restore_group(pool, chat_id, now=now))
        await _wait_for_lock_wait(pool, query_contains="INSERT INTO groups")
        await gate_conn.execute("SELECT pg_advisory_unlock($1)", lock_key)

        assert await cleanup_task == 1
        await restore_task
    finally:
        await gate_conn.execute("SELECT pg_advisory_unlock($1)", lock_key)
        await pool.release(gate_conn)
        for task in (cleanup_task, restore_task):
            if task is not None and not task.done():
                await asyncio.gather(task, return_exceptions=True)
        await _remove_group_lock_gate(pool)

    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT departed_at FROM groups WHERE group_id = $1", chat_id
        ) is None
        assert await conn.fetchval(
            "SELECT count(*) FROM users WHERE chat_id = $1 AND user_id = $2",
            chat_id,
            user_id,
        ) == 0


async def test_unpin_operations_coexist_for_one_user_and_current_pointer_moves(clean_db):
    pool = clean_db

    await create_global_mute_unpin_operation(pool, "op-old", 42, 100, 1001, 1000, now=900)
    await create_global_mute_unpin_operation(pool, "op-new", 42, 100, 1002, 2000, now=1900)

    operations = await get_pending_global_mute_unpin_operations_for_user(pool, 42)
    current = await get_current_global_mute_pin(pool, 42)

    assert {row["operation_id"] for row in operations} == {"op-old", "op-new"}
    assert current["operation_id"] == "op-new"
    assert current["message_id"] == 1002


async def test_operation_creation_rolls_back_with_current_pointer(clean_db):
    pool = clean_db
    async with pool.acquire() as conn:
        await conn.execute(
            """
            CREATE OR REPLACE FUNCTION fail_pin_insert() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'forced pin failure';
            END;
            $$ LANGUAGE plpgsql;
            CREATE TRIGGER fail_pin_insert_trigger
            BEFORE INSERT ON global_mute_pins
            FOR EACH ROW EXECUTE FUNCTION fail_pin_insert();
            """
        )
    try:
        with pytest.raises(Exception, match="forced pin failure"):
            await create_global_mute_unpin_operation(
                pool, "rollback-op", 42, 100, 1003, 3000, now=2900
            )
        assert await get_global_mute_unpin_operation(pool, "rollback-op") is None
        assert await get_current_global_mute_pin(pool, 42) is None
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DROP TRIGGER fail_pin_insert_trigger ON global_mute_pins")
            await conn.execute("DROP FUNCTION fail_pin_insert()")


async def test_claim_is_atomic_and_expired_processing_can_be_recovered(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "claim-op", 42, 100, 1004, 3900, now=3900)

    claimed = await asyncio.gather(
        claim_global_mute_unpin_operation(pool, "claim-op", now=3900),
        claim_global_mute_unpin_operation(pool, "claim-op", now=3900),
    )
    assert sum(item is not None for item in claimed) == 1

    assert await recover_expired_global_mute_unpin_operations(pool, now=4100) == 0
    assert await recover_expired_global_mute_unpin_operations(pool, now=4301) == 1
    operation = await get_global_mute_unpin_operation(pool, "claim-op")
    assert operation["status"] == "pending"
    assert operation["processing_at"] is None


async def test_non_expired_processing_operation_is_untouched(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "lease-op", 42, 100, 1005, 4900, now=4900)
    claimed = await claim_global_mute_unpin_operation(pool, "lease-op", now=4900)

    assert await recover_expired_global_mute_unpin_operations(pool, now=5100) == 0
    operation = await get_global_mute_unpin_operation(pool, "lease-op")
    assert operation["status"] == "processing"
    assert operation["processing_at"] == claimed["processing_at"]


async def test_retry_state_requires_current_claim_and_updates_next_attempt(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "retry-op", 42, 100, 1006, 5900, now=5900)
    claimed = await claim_global_mute_unpin_operation(pool, "retry-op", now=5900)

    assert await return_global_mute_unpin_operation_to_pending(
        pool, "retry-op", claimed["processing_at"], 5950, "temporary", now=5940
    ) is True
    assert await update_global_mute_unpin_next_attempt(pool, "retry-op", 5960) is True
    operation = await get_global_mute_unpin_operation(pool, "retry-op")
    assert operation["status"] == "pending"
    assert operation["next_attempt_at"] == 5960


async def test_fifth_failed_attempt_persists_failure_and_cannot_be_claimed(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "failed-op", 42, 100, 1010, 9900, now=9900)
    for attempt in range(1, 6):
        claimed = await claim_global_mute_unpin_operation(
            pool, "failed-op", now=9900 + attempt
        )
        assert claimed["attempt_count"] == attempt
        if attempt < 5:
            assert await return_global_mute_unpin_operation_to_pending(
                pool,
                "failed-op",
                claimed["processing_at"],
                9900 + attempt,
                f"temporary {attempt}",
                now=9900 + attempt,
            ) is True
        else:
            assert await return_global_mute_unpin_operation_to_pending(
                pool,
                "failed-op",
                claimed["processing_at"],
                9905,
                "permanent final failure",
                now=9905,
            ) is True

    failed = await get_global_mute_unpin_operation(pool, "failed-op")
    assert failed["status"] == "failed"
    assert failed["failed_at"] == 9905
    assert failed["last_error"] == "permanent final failure"
    assert failed["attempt_count"] == 5
    assert await claim_global_mute_unpin_operation(pool, "failed-op", now=10000) is None
    assert not any(
        item["operation_id"] == "failed-op"
        for item in await get_pending_global_mute_unpin_operations(pool)
    )


async def test_rejected_claim_does_not_increment_and_expired_worker_cannot_record_failure(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "lease-owner", 42, 100, 1011, 10000, now=10000)
    first = await claim_global_mute_unpin_operation(pool, "lease-owner", now=10000)
    assert first["attempt_count"] == 1
    assert await claim_global_mute_unpin_operation(pool, "lease-owner", now=10100) is None
    unchanged = await get_global_mute_unpin_operation(pool, "lease-owner")
    assert unchanged["attempt_count"] == 1

    await recover_expired_global_mute_unpin_operations(pool, now=10301)
    second = await claim_global_mute_unpin_operation(pool, "lease-owner", now=10301)
    assert second["attempt_count"] == 2
    assert await fail_global_mute_unpin_operation(
        pool, "lease-owner", first["processing_at"], "stale failure", now=10302
    ) is False
    current = await get_global_mute_unpin_operation(pool, "lease-owner")
    assert current["status"] == "processing"
    assert current["last_error"] is None


async def test_permanent_failure_keeps_current_pin_pointer_and_recovery_excludes_it(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "permanent-op", 42, 100, 1012, 11000, now=11000)
    claimed = await claim_global_mute_unpin_operation(pool, "permanent-op", now=11000)
    assert await fail_global_mute_unpin_operation(
        pool, "permanent-op", claimed["processing_at"], "bad request", now=11001
    ) is True

    assert await recover_expired_global_mute_unpin_operations(pool, now=12000) == 0
    operation = await get_global_mute_unpin_operation(pool, "permanent-op")
    current = await get_current_global_mute_pin(pool, 42)
    assert operation["status"] == "failed"
    assert current["operation_id"] == "permanent-op"


async def test_old_operation_cannot_delete_new_current_pointer(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "old-op", 42, 100, 1007, 6900, now=6900)
    await create_global_mute_unpin_operation(pool, "new-op", 42, 100, 1008, 8000, now=7900)
    claimed = await claim_global_mute_unpin_operation(pool, "old-op", now=6900)

    assert await complete_global_mute_unpin_operation(
        pool, "old-op", claimed["processing_at"]
    ) is True
    current = await get_current_global_mute_pin(pool, 42)
    assert current["operation_id"] == "new-op"
    assert current["message_id"] == 1008


async def test_completion_and_pointer_deletion_are_atomic(clean_db):
    pool = clean_db
    await create_global_mute_unpin_operation(pool, "complete-op", 42, 100, 1009, 8900, now=8900)
    claimed = await claim_global_mute_unpin_operation(pool, "complete-op", now=8900)
    async with pool.acquire() as conn:
        await conn.execute(
            """
            CREATE OR REPLACE FUNCTION fail_pin_delete() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'forced delete failure';
            END;
            $$ LANGUAGE plpgsql;
            CREATE TRIGGER fail_pin_delete_trigger
            BEFORE DELETE ON global_mute_pins
            FOR EACH ROW EXECUTE FUNCTION fail_pin_delete();
            """
        )
    try:
        with pytest.raises(Exception, match="forced delete failure"):
            await complete_global_mute_unpin_operation(
                pool, "complete-op", claimed["processing_at"]
            )
        operation = await get_global_mute_unpin_operation(pool, "complete-op")
        assert operation["status"] == "processing"
        assert await get_current_global_mute_pin(pool, 42) is not None
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DROP TRIGGER fail_pin_delete_trigger ON global_mute_pins")
            await conn.execute("DROP FUNCTION fail_pin_delete()")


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


async def test_remove_chat_existing(clean_db):
    """remove_chat must delete all rows for a chat_id across all 4 tables."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES ($1, 1000)", 100
    )
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) VALUES ($1, TRUE, FALSE, 2000)", 100
    )
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), (2, 100)",
        42,
        100,
    )

    # Verify data exists in all tables
    count_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1", 100
    )
    count_cooldown = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = $1", 100
    )
    count_state = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1", 100
    )
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = $1", 100
    )
    assert count_users == 1
    assert count_cooldown == 1
    assert count_state == 1
    assert count_exceptions == 2

    await remove_chat(pool, chat_id=100)

    # Verify all rows deleted
    count_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1", 100
    )
    count_cooldown = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = $1", 100
    )
    count_state = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1", 100
    )
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = $1", 100
    )
    assert count_users == 0, "users row must be deleted"
    assert count_cooldown == 0, "convene_cooldown row must be deleted"
    assert count_state == 0, "convene_state row must be deleted"
    assert count_exceptions == 0, "global_mute_chat_exceptions rows must be deleted"


async def test_remove_chat_nonexistent(clean_db):
    """remove_chat for a missing chat_id must be a silent no-op (idempotent)."""
    pool = clean_db

    # Execute 4 DELETEs via remove_chat — must not raise
    await remove_chat(pool, chat_id=999)

    # Verify counts remain 0 (no data to delete)
    count_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1", 999
    )
    count_cooldown = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = $1", 999
    )
    count_state = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1", 999
    )
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = $1", 999
    )
    assert count_users == 0
    assert count_cooldown == 0
    assert count_state == 0
    assert count_exceptions == 0


async def test_remove_chat_partial(clean_db):
    """remove_chat must delete rows only from tables that contain the chat_id,
    and must not raise if some tables do not contain it.

    Creates data in only 2 of the 4 tables, calls remove_chat, and verifies
    that the created rows are gone while the absence in other tables is benign.
    """
    pool = clean_db

    # Create data in only users and convene_cooldown tables
    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES ($1, 1000)", 100
    )

    # Verify data exists in 2 tables only
    count_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1", 100
    )
    count_cooldown = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = $1", 100
    )
    count_state = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1", 100
    )
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = $1", 100
    )
    assert count_users == 1
    assert count_cooldown == 1
    assert count_state == 0
    assert count_exceptions == 0

    # Remove the chat — should clean up only the tables that had data
    await remove_chat(pool, chat_id=100)

    # Verify the created rows are deleted
    count_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1", 100
    )
    count_cooldown = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = $1", 100
    )
    # Verify tables that had no data remain empty (no error)
    count_state = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1", 100
    )
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = $1", 100
    )
    assert count_users == 0, "users row must be deleted"
    assert count_cooldown == 0, "convene_cooldown row must be deleted"
    assert count_state == 0, "convene_state must remain 0 (no data to delete)"
    assert count_exceptions == 0, "global_mute_chat_exceptions must remain 0 (no data to delete)"


async def test_get_users_for_chat_returns_users(clean_db):
    """get_users_for_chat must return all users for a chat with all fields."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await add_or_update_user(
        pool, chat_id=100, user_id=43, username="bob", first_name="Bob"
    )

    result = await get_users_for_chat(pool, chat_id=100)

    assert len(result) == 2
    by_user = {r["user_id"]: r for r in result}
    for r in result:
        assert set(r.keys()) == {"chat_id", "user_id", "username", "first_name", "last_seen", "mode", "muted_until"}
    assert by_user[42]["chat_id"] == 100
    assert by_user[42]["username"] == "alice"
    assert by_user[42]["first_name"] == "Alice"
    assert by_user[42]["mode"] == "both"
    assert by_user[42]["muted_until"] == 0
    assert by_user[43]["chat_id"] == 100
    assert by_user[43]["username"] == "bob"
    assert by_user[43]["first_name"] == "Bob"
    assert by_user[43]["mode"] == "both"
    assert by_user[43]["muted_until"] == 0


async def test_get_users_for_chat_ordering(clean_db):
    """Results must be ordered by last_seen ASC, then user_id ASC."""
    pool = clean_db

    # Insert with explicit last_seen to control ordering
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 1, 'A', 'A', 300, 'both', 0)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 2, 'B', 'B', 100, 'both', 0)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 3, 'C', 'C', 200, 'both', 0)"
    )

    result = await get_users_for_chat(pool, chat_id=100)

    assert len(result) == 3
    assert [r["user_id"] for r in result] == [2, 3, 1], "order must be last_seen ASC, user_id ASC"


async def test_get_users_for_chat_empty(clean_db):
    """get_users_for_chat for a chat with no users must return empty list."""
    pool = clean_db

    result = await get_users_for_chat(pool, chat_id=999)

    assert result == []


async def test_get_users_for_chat_filters_by_chat(clean_db):
    """get_users_for_chat must only return users for the specified chat_id."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await add_or_update_user(
        pool, chat_id=200, user_id=50, username="carol", first_name="Carol"
    )

    result = await get_users_for_chat(pool, chat_id=100)

    assert len(result) == 1
    assert result[0]["chat_id"] == 100
    assert result[0]["user_id"] == 42
    assert result[0]["username"] == "alice"


async def test_get_user_chats_existing(clean_db):
    """get_user_chats must return all chats for a user with all fields."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await add_or_update_user(
        pool, chat_id=200, user_id=42, username="alice2", first_name="Alice Two"
    )

    result = await get_user_chats(pool, user_id=42)

    assert len(result) == 2
    for r in result:
        assert set(r.keys()) == {"chat_id", "mode", "muted_until"}
    chats = {r["chat_id"]: r for r in result}
    assert chats[100]["mode"] == "both"
    assert chats[100]["muted_until"] == 0
    assert chats[200]["mode"] == "both"
    assert chats[200]["muted_until"] == 0


async def test_get_user_chats_ordering(clean_db):
    """Results must be ordered by chat_id ASC."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=300, user_id=42, username="c", first_name="C"
    )
    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="a", first_name="A"
    )
    await add_or_update_user(
        pool, chat_id=200, user_id=42, username="b", first_name="B"
    )

    result = await get_user_chats(pool, user_id=42)

    assert len(result) == 3
    assert [r["chat_id"] for r in result] == [100, 200, 300]


async def test_get_user_chats_empty(clean_db):
    """get_user_chats for a user with no chats must return empty list."""
    pool = clean_db

    result = await get_user_chats(pool, user_id=999)

    assert result == []


async def test_get_user_chats_filters_by_user(clean_db):
    """get_user_chats must only return chats for the specified user_id."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await add_or_update_user(
        pool, chat_id=200, user_id=50, username="bob", first_name="Bob"
    )

    result = await get_user_chats(pool, user_id=42)

    assert len(result) == 1
    assert set(result[0].keys()) == {"chat_id", "mode", "muted_until"}
    assert result[0]["chat_id"] == 100
    assert result[0]["mode"] == "both"
    assert result[0]["muted_until"] == 0


async def test_get_user_count_with_users(clean_db):
    """get_user_count must return the correct number of users for a chat."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await add_or_update_user(
        pool, chat_id=100, user_id=43, username="bob", first_name="Bob"
    )

    count = await get_user_count(pool, chat_id=100)

    assert count == 2


async def test_get_user_count_zero(clean_db):
    """get_user_count for a chat with no users must return 0."""
    pool = clean_db

    count = await get_user_count(pool, chat_id=999)

    assert count == 0


async def test_set_user_mode_existing(clean_db):
    """set_user_mode must update the mode of an existing user."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )

    count_before = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )
    assert count_before == 1

    await set_user_mode(pool, chat_id=100, user_id=42, mode="dm_only")

    # Verify the actual mode value via SELECT (as required)
    row = await pool.fetchrow(
        "SELECT mode FROM users WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )
    assert row is not None
    assert row["mode"] == "dm_only", "mode must be updated to dm_only"
    # Verify count unchanged
    count_after = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )
    assert count_after == 1


async def test_set_user_mode_nonexistent(clean_db):
    """set_user_mode for a missing user must be a silent no-op (idempotent)."""
    pool = clean_db

    await set_user_mode(pool, chat_id=999, user_id=999, mode="dm_only")

    # Verify no error occurred and no rows were affected
    count = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2",
        999,
        999,
    )
    assert count == 0


async def test_set_user_mode_check_constraint(clean_db):
    """set_user_mode with an invalid mode value must raise CheckViolationError."""
    import asyncpg

    pool = clean_db

    # Create a user first
    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )

    # Attempt to set an invalid mode — should raise CheckViolationError
    with pytest.raises(asyncpg.CheckViolationError):
        await set_user_mode(pool, chat_id=100, user_id=42, mode="invalid_mode")


async def test_get_user_mode_existing(clean_db):
    """get_user_mode must return the mode of an existing user."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )

    mode = await get_user_mode(pool, chat_id=100, user_id=42)

    assert mode == "both", "default mode must be 'both'"


async def test_get_user_mode_after_update(clean_db):
    """get_user_mode must reflect mode changes made by set_user_mode."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await set_user_mode(pool, chat_id=100, user_id=42, mode="dm_only")

    mode = await get_user_mode(pool, chat_id=100, user_id=42)

    assert mode == "dm_only", "mode must reflect set_user_mode update"


async def test_get_user_mode_nonexistent(clean_db):
    """get_user_mode for a missing user must return default 'both'."""
    pool = clean_db

    mode = await get_user_mode(pool, chat_id=999, user_id=999)

    assert mode == "both", "default mode must be 'both' for nonexistent user"


async def test_set_global_mute_insert_new(clean_db):
    """set_global_mute must insert a new mute and clear chat exceptions."""
    pool = clean_db

    # Pre-create some chat exceptions for the user
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), ($1, $3)",
        42,
        100,
        200,
    )
    # Pre-create exceptions for another user (should not be affected)
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2)",
        99,
        100,
    )

    await set_global_mute(pool, user_id=42, muted_until=1234567890)

    # Verify mute was inserted
    row = await pool.fetchrow(
        "SELECT muted_until FROM global_mutes WHERE user_id = $1",
        42,
    )
    assert row is not None
    assert row["muted_until"] == 1234567890

    # Verify user's chat exceptions were cleared
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        42,
    )
    assert count_exceptions == 0, "user's chat exceptions must be cleared"

    # Verify other user's exceptions untouched
    count_other = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        99,
    )
    assert count_other == 1, "other user's exceptions must be untouched"

    # Verify no duplicate rows
    count_mutes = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mutes WHERE user_id = $1",
        42,
    )
    assert count_mutes == 1, "no duplicate mute rows"


async def test_set_global_mute_update_existing(clean_db):
    """set_global_mute must update existing mute and clear chat exceptions."""
    pool = clean_db

    # Pre-create existing mute with old value
    await pool.execute(
        "INSERT INTO global_mutes (user_id, muted_until) VALUES ($1, $2)",
        42,
        1000,
    )
    # Pre-create chat exceptions for the user
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), ($1, $3)",
        42,
        100,
        200,
    )

    await set_global_mute(pool, user_id=42, muted_until=9999999999)

    # Verify mute was updated
    row = await pool.fetchrow(
        "SELECT muted_until FROM global_mutes WHERE user_id = $1",
        42,
    )
    assert row is not None
    assert row["muted_until"] == 9999999999, "muted_until must be updated"

    # Verify chat exceptions were also cleared on update
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        42,
    )
    assert count_exceptions == 0, "chat exceptions must be cleared even on update"

    # Verify no duplicate rows
    count_mutes = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mutes WHERE user_id = $1",
        42,
    )
    assert count_mutes == 1, "no duplicate mute rows"


async def test_set_global_mute_clears_chat_exceptions(clean_db):
    """set_global_mute must clear only the target user's chat exceptions."""
    pool = clean_db

    # Create exceptions for target user across multiple chats
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), ($1, $3), ($1, $4)",
        42,
        100,
        200,
        300,
    )
    # Create exceptions for another user (should remain)
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), ($1, $3)",
        99,
        100,
        200,
    )
    # Create exceptions for third user in a different chat
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2)",
        101,
        999,
    )

    await set_global_mute(pool, user_id=42, muted_until=5555555555)

    # Target user's exceptions must all be gone
    count_target = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        42,
    )
    assert count_target == 0, "all target user's exceptions must be cleared"

    # Other users' exceptions must remain
    count_other1 = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        99,
    )
    count_other2 = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        101,
    )
    assert count_other1 == 2, "other user 99 exceptions must remain"
    assert count_other2 == 1, "other user 101 exceptions must remain"


async def test_get_global_mute_existing(clean_db):
    """get_global_mute must return muted_until for existing mute."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO global_mutes (user_id, muted_until) VALUES ($1, $2)",
        42,
        1234567890,
    )

    result = await get_global_mute(pool, user_id=42)

    assert result == 1234567890


async def test_get_global_mute_nonexistent(clean_db):
    """get_global_mute must return 0 for non-existent mute."""
    pool = clean_db

    result = await get_global_mute(pool, user_id=999)

    assert result == 0


async def test_clear_global_mute_existing(clean_db):
    """clear_global_mute must delete mute and all chat exceptions for the user."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO global_mutes (user_id, muted_until) VALUES ($1, $2)",
        42,
        1234567890,
    )
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), ($1, $3), ($1, $4)",
        42,
        100,
        200,
        300,
    )
    # Other user's exceptions should remain
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2)",
        99,
        100,
    )

    await clear_global_mute(pool, user_id=42)

    # Verify mute deleted
    count_mutes = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mutes WHERE user_id = $1",
        42,
    )
    assert count_mutes == 0

    # Verify user's exceptions deleted
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        42,
    )
    assert count_exceptions == 0

    # Other user's exceptions untouched
    count_other = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        99,
    )
    assert count_other == 1


async def test_clear_global_mute_nonexistent(clean_db):
    """clear_global_mute for non-existent user must be silent no-op."""
    pool = clean_db

    await clear_global_mute(pool, user_id=999)

    count_mutes = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mutes WHERE user_id = $1",
        999,
    )
    assert count_mutes == 0

    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        999,
    )
    assert count_exceptions == 0


async def test_clear_global_mute_for_chat_new(clean_db):
    """clear_global_mute_for_chat must insert exception for new pair (idempotent)."""
    pool = clean_db

    await clear_global_mute_for_chat(pool, user_id=42, chat_id=100)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1 AND chat_id = $2",
        42,
        100,
    )
    assert count == 1

    # Call again - should still be 1 (idempotent)
    await clear_global_mute_for_chat(pool, user_id=42, chat_id=100)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1 AND chat_id = $2",
        42,
        100,
    )
    assert count == 1


async def test_clear_global_mute_for_chat_existing(clean_db):
    """clear_global_mute_for_chat must be idempotent when exception already exists."""
    pool = clean_db

    # Pre-create exception
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2)",
        42,
        100,
    )

    await clear_global_mute_for_chat(pool, user_id=42, chat_id=100)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1 AND chat_id = $2",
        42,
        100,
    )
    assert count == 1


async def test_remove_global_mute_for_chat(clean_db):
    """remove_global_mute_for_chat deletes only the selected exception."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), ($1, $3)",
        42,
        100,
        200,
    )

    await remove_global_mute_for_chat(pool, user_id=42, chat_id=100)

    assert await is_global_mute_cleared_for_chat(pool, 42, 100) is False
    assert await is_global_mute_cleared_for_chat(pool, 42, 200) is True


async def test_is_global_mute_cleared_for_chat_true(clean_db):
    """is_global_mute_cleared_for_chat must return True when exception exists."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2)",
        42,
        100,
    )

    result = await is_global_mute_cleared_for_chat(pool, user_id=42, chat_id=100)

    assert result is True


async def test_is_global_mute_cleared_for_chat_false(clean_db):
    """is_global_mute_cleared_for_chat must return False when exception does not exist."""
    pool = clean_db

    result = await is_global_mute_cleared_for_chat(pool, user_id=999, chat_id=999)

    assert result is False


async def test_clear_global_mute_rollback(clean_db):
    """
    Verify clear_global_mute executes both DELETEs in a single transaction.

    A PostgreSQL BEFORE DELETE trigger on global_mute_chat_exceptions raises
    an exception during the second DELETE. Since both statements run inside
    async with conn.transaction(), the first DELETE is rolled back too,
    leaving both tables with the original data.
    """
    import asyncpg

    pool = clean_db

    # Create a function that always raises
    await pool.execute(
        """
        CREATE OR REPLACE FUNCTION raise_on_delete()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'forced rollback';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    # Create BEFORE DELETE trigger on global_mute_chat_exceptions
    await pool.execute(
        """
        CREATE TRIGGER trigger_raise_on_delete
        BEFORE DELETE ON global_mute_chat_exceptions
        FOR EACH ROW EXECUTE FUNCTION raise_on_delete();
        """
    )

    try:
        # Pre-insert data into both tables
        await pool.execute(
            "INSERT INTO global_mutes (user_id, muted_until) VALUES ($1, $2)",
            42,
            1234567890,
        )
        await pool.execute(
            "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES ($1, $2), ($1, $3)",
            42,
            100,
            200,
        )

        # Call clear_global_mute - should raise due to trigger
        with pytest.raises(asyncpg.PostgresError):
            await clear_global_mute(pool, user_id=42)

    finally:
        # Clean up trigger and function
        await pool.execute(
            "DROP TRIGGER IF EXISTS trigger_raise_on_delete ON global_mute_chat_exceptions"
        )
        await pool.execute("DROP FUNCTION IF EXISTS raise_on_delete()")

    # After rollback, both tables must still contain the original data
    count_mutes = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mutes WHERE user_id = $1",
        42,
    )
    count_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE user_id = $1",
        42,
    )

    assert count_mutes == 1, "mute row must survive rolled-back transaction"
    assert count_exceptions == 2, "exceptions rows must survive rolled-back transaction"


async def test_set_global_mute_pin_insert_and_update(clean_db):
    """set_global_mute_pin must insert a new pin and update an existing one."""
    pool = clean_db

    # Insert a new pin
    await set_global_mute_pin(
        pool, user_id=42, chat_id=100, message_id=111, muted_until=1000
    )

    row = await pool.fetchrow(
        "SELECT user_id, chat_id, message_id, muted_until "
        "FROM global_mute_pins WHERE user_id = $1",
        42,
    )
    assert row is not None
    assert row["chat_id"] == 100
    assert row["message_id"] == 111
    assert row["muted_until"] == 1000

    # UPSERT with different values — must update, not duplicate
    await set_global_mute_pin(
        pool, user_id=42, chat_id=200, message_id=222, muted_until=2000
    )

    rows = await pool.fetch(
        "SELECT user_id, chat_id, message_id, muted_until "
        "FROM global_mute_pins WHERE user_id = $1",
        42,
    )
    assert len(rows) == 1, "UPSERT must not create a duplicate row"
    assert rows[0]["chat_id"] == 200
    assert rows[0]["message_id"] == 222
    assert rows[0]["muted_until"] == 2000


async def test_get_global_mute_pin_existing(clean_db):
    """get_global_mute_pin must return a dict with pin fields."""
    pool = clean_db

    await set_global_mute_pin(
        pool, user_id=42, chat_id=100, message_id=111, muted_until=1000
    )

    pin = await get_global_mute_pin(pool, user_id=42)

    assert pin is not None
    assert pin == {
        "chat_id": 100,
        "message_id": 111,
        "muted_until": 1000,
        "operation_id": "legacy:42",
    }


async def test_get_global_mute_pin_nonexistent(clean_db):
    """get_global_mute_pin must return None for a missing pin."""
    pool = clean_db

    pin = await get_global_mute_pin(pool, user_id=999)

    assert pin is None


async def test_get_pending_global_mute_pins_empty(clean_db):
    """get_pending_global_mute_pins must return empty list when table is empty."""
    pool = clean_db

    pins = await get_pending_global_mute_pins(pool)

    assert pins == []


async def test_get_pending_global_mute_pins_returns_rows(clean_db):
    """get_pending_global_mute_pins must return all rows as list of dicts."""
    pool = clean_db

    await set_global_mute_pin(
        pool, user_id=42, chat_id=100, message_id=111, muted_until=1000
    )
    await set_global_mute_pin(
        pool, user_id=99, chat_id=200, message_id=222, muted_until=2000
    )
    await set_global_mute_pin(
        pool, user_id=101, chat_id=300, message_id=333, muted_until=3000
    )

    pins = await get_pending_global_mute_pins(pool)

    assert len(pins) == 3
    by_user = {p["user_id"]: p for p in pins}
    for p in pins:
        assert set(p.keys()) == {"user_id", "chat_id", "message_id", "muted_until"}
    assert by_user[42] == {
        "user_id": 42,
        "chat_id": 100,
        "message_id": 111,
        "muted_until": 1000,
    }
    assert by_user[99] == {
        "user_id": 99,
        "chat_id": 200,
        "message_id": 222,
        "muted_until": 2000,
    }
    assert by_user[101] == {
        "user_id": 101,
        "chat_id": 300,
        "message_id": 333,
        "muted_until": 3000,
    }


async def test_delete_global_mute_pin_existing(clean_db):
    """delete_global_mute_pin must delete an existing pin."""
    pool = clean_db

    await set_global_mute_pin(
        pool, user_id=42, chat_id=100, message_id=111, muted_until=1000
    )

    count_before = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_pins WHERE user_id = $1",
        42,
    )
    assert count_before == 1

    await delete_global_mute_pin(pool, user_id=42)

    count_after = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_pins WHERE user_id = $1",
        42,
    )
    assert count_after == 0, "pin must be deleted"


async def test_delete_global_mute_pin_nonexistent(clean_db):
    """delete_global_mute_pin for a missing pin must be a silent no-op."""
    pool = clean_db

    await delete_global_mute_pin(pool, user_id=999)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_pins WHERE user_id = $1",
        999,
    )
    assert count == 0


async def test_new_global_mute_operations_have_unique_ids_and_keep_old_operations(clean_db):
    pool = clean_db
    first = await create_global_mute_unpin_operation_for_user(
        pool, 42, 100, 501, 1000, now=100
    )
    second = await create_global_mute_unpin_operation_for_user(
        pool, 42, 100, 502, 2000, now=200
    )

    assert first != second
    assert await get_global_mute_unpin_operation(pool, first) is not None
    assert await get_global_mute_unpin_operation(pool, second) is not None
    current = await get_current_global_mute_pin(pool, 42)
    assert current == {
        "user_id": 42,
        "chat_id": 100,
        "message_id": 502,
        "muted_until": 2000,
        "operation_id": second,
    }


async def test_delete_pending_operation_is_operation_scoped(clean_db):
    pool = clean_db
    old = await create_global_mute_unpin_operation_for_user(
        pool, 42, 100, 601, 1000, now=100
    )
    current = await create_global_mute_unpin_operation_for_user(
        pool, 42, 100, 602, 2000, now=200
    )

    assert await delete_pending_global_mute_unpin_operation(pool, old) is True
    assert await get_global_mute_unpin_operation(pool, old) is None
    assert await get_global_mute_unpin_operation(pool, current) is not None
    assert (await get_current_global_mute_pin(pool, 42))["operation_id"] == current


async def test_add_dm_user_new(clean_db):
    """add_dm_user must insert a new dm_user with dm_enabled = TRUE."""
    pool = clean_db

    await add_dm_user(pool, user_id=42)

    row = await pool.fetchrow(
        "SELECT user_id, dm_enabled FROM dm_users WHERE user_id = $1",
        42,
    )
    assert row is not None
    assert row["user_id"] == 42
    assert row["dm_enabled"] is True


async def test_add_dm_user_idempotent(clean_db):
    """add_dm_user must update dm_enabled to TRUE and not create duplicates."""
    pool = clean_db

    await add_dm_user(pool, user_id=42)

    # Manually set dm_enabled = FALSE to simulate state change
    await pool.execute(
        "UPDATE dm_users SET dm_enabled = FALSE WHERE user_id = $1",
        42,
    )

    count_before = await pool.fetchval(
        "SELECT COUNT(*) FROM dm_users WHERE user_id = $1",
        42,
    )
    assert count_before == 1

    # Re-add — must set dm_enabled back to TRUE and not duplicate
    await add_dm_user(pool, user_id=42)

    row = await pool.fetchrow(
        "SELECT user_id, dm_enabled FROM dm_users WHERE user_id = $1",
        42,
    )
    assert row is not None
    assert row["dm_enabled"] is True

    count_after = await pool.fetchval(
        "SELECT COUNT(*) FROM dm_users WHERE user_id = $1",
        42,
    )
    assert count_after == 1, "add_dm_user must not create a duplicate row"


async def test_get_dm_user_ids_empty(clean_db):
    """get_dm_user_ids must return empty list when table is empty."""
    pool = clean_db

    ids = await get_dm_user_ids(pool)

    assert ids == []


async def test_get_dm_user_ids_returns_ids(clean_db):
    """get_dm_user_ids must return all user_id values."""
    pool = clean_db

    await add_dm_user(pool, user_id=42)
    await add_dm_user(pool, user_id=99)
    await add_dm_user(pool, user_id=101)

    ids = await get_dm_user_ids(pool)

    assert len(ids) == 3
    assert set(ids) == {42, 99, 101}


async def test_get_dm_user_ids_excludes_disabled_allowlist_entries(clean_db):
    """get_dm_user_ids must return only enabled DM allowlist entries."""
    pool = clean_db

    await add_dm_user(pool, user_id=42)
    await add_dm_user(pool, user_id=99)
    await pool.execute(
        "UPDATE dm_users SET dm_enabled = FALSE WHERE user_id = $1", 99
    )

    ids = await get_dm_user_ids(pool)

    assert ids == [42]


async def test_get_convene_cooldown_existing(clean_db):
    """get_convene_cooldown must return last_convene_at for existing record."""
    pool = clean_db

    await set_convene_cooldown(pool, chat_id=100, last_convene_at=5000)

    value = await get_convene_cooldown(pool, chat_id=100)

    assert value == 5000


async def test_get_convene_cooldown_nonexistent(clean_db):
    """get_convene_cooldown must return 0 for missing record."""
    pool = clean_db

    value = await get_convene_cooldown(pool, chat_id=999)

    assert value == 0


async def test_set_convene_cooldown_create(clean_db):
    """set_convene_cooldown must insert a new record."""
    pool = clean_db

    await set_convene_cooldown(pool, chat_id=100, last_convene_at=5000)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = $1",
        100,
    )
    assert count == 1

    value = await get_convene_cooldown(pool, chat_id=100)
    assert value == 5000


async def test_set_convene_cooldown_update(clean_db):
    """set_convene_cooldown must update an existing record via UPSERT."""
    pool = clean_db

    await set_convene_cooldown(pool, chat_id=100, last_convene_at=5000)

    await set_convene_cooldown(pool, chat_id=100, last_convene_at=6000)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = $1",
        100,
    )
    assert count == 1, "UPSERT must not create a duplicate row"

    value = await get_convene_cooldown(pool, chat_id=100)
    assert value == 6000


async def test_get_convene_state_existing(clean_db):
    """get_convene_state must return a dict with all fields."""
    pool = clean_db

    await set_convene_state(pool, chat_id=100, active=True, stopped=False, started_at=7000)

    state = await get_convene_state(pool, chat_id=100)

    assert state is not None
    assert state["active"] is True
    assert state["stopped"] is False
    assert state["started_at"] == 7000
    assert state["run_id"]
    assert state["updated_at"] == 7000


async def test_get_convene_state_nonexistent(clean_db):
    """get_convene_state must return None for missing record."""
    pool = clean_db

    state = await get_convene_state(pool, chat_id=999)

    assert state is None


async def test_set_convene_state_create(clean_db):
    """set_convene_state must insert a new record."""
    pool = clean_db

    await set_convene_state(pool, chat_id=100, active=True, stopped=False, started_at=7000)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1",
        100,
    )
    assert count == 1


async def test_set_convene_state_update(clean_db):
    """set_convene_state must update an existing record with all fields."""
    pool = clean_db

    await set_convene_state(pool, chat_id=100, active=True, stopped=False, started_at=7000)
    await set_convene_state(pool, chat_id=100, active=False, stopped=True, started_at=8000)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1",
        100,
    )
    assert count == 1, "UPSERT must not create a duplicate row"

    state = await get_convene_state(pool, chat_id=100)
    assert state["active"] is False
    assert state["stopped"] is True
    assert state["started_at"] == 8000
    assert state["run_id"]
    assert state["updated_at"] == 8000


async def test_update_convene_state_only_active(clean_db):
    """update_convene_state with only active must preserve stopped and started_at."""
    pool = clean_db

    await set_convene_state(pool, chat_id=100, active=True, stopped=False, started_at=7000)

    await update_convene_state(pool, chat_id=100, active=False)

    state = await get_convene_state(pool, chat_id=100)
    assert state is not None
    assert state["active"] is False
    assert state["stopped"] is False
    assert state["started_at"] == 7000


async def test_update_convene_state_only_stopped(clean_db):
    """update_convene_state with only stopped must preserve active and started_at."""
    pool = clean_db

    await set_convene_state(pool, chat_id=100, active=True, stopped=False, started_at=7000)

    await update_convene_state(pool, chat_id=100, stopped=True)

    state = await get_convene_state(pool, chat_id=100)
    assert state is not None
    assert state["active"] is True
    assert state["stopped"] is True
    assert state["started_at"] == 7000


async def test_update_convene_state_both(clean_db):
    """update_convene_state with both args must update both fields."""
    pool = clean_db

    await set_convene_state(pool, chat_id=100, active=True, stopped=False, started_at=7000)

    await update_convene_state(pool, chat_id=100, active=False, stopped=True)

    state = await get_convene_state(pool, chat_id=100)
    assert state is not None
    assert state["active"] is False
    assert state["stopped"] is True
    assert state["started_at"] == 7000


async def test_update_convene_state_no_args(clean_db):
    """update_convene_state with no args must leave record unchanged."""
    pool = clean_db

    await set_convene_state(pool, chat_id=100, active=True, stopped=False, started_at=7000)

    await update_convene_state(pool, chat_id=100)

    state = await get_convene_state(pool, chat_id=100)
    assert state is not None
    assert state["active"] is True
    assert state["stopped"] is False
    assert state["started_at"] == 7000
    assert state["run_id"]
    assert state["updated_at"] == 7000


async def test_update_convene_state_nonexistent(clean_db):
    """update_convene_state on missing record must not create a new row."""
    pool = clean_db

    await update_convene_state(pool, chat_id=999, active=True)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = $1",
        999,
    )
    assert count == 0


async def test_set_mute_existing(clean_db):
    """set_mute must update muted_until for an existing user."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await pool.execute(
        "UPDATE users SET muted_until = 111 WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )

    await set_mute(pool, chat_id=100, user_id=42, muted_until=222)

    # Verify via get_mute
    value = await get_mute(pool, chat_id=100, user_id=42)
    assert value == 222, "get_mute must reflect the updated muted_until"

    # Verify via direct SELECT
    row = await pool.fetchval(
        "SELECT muted_until FROM users WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )
    assert row == 222, "DB must store the updated muted_until"


async def test_set_mute_nonexistent(clean_db):
    """set_mute for a missing user must be a silent no-op (no row created)."""
    pool = clean_db

    await set_mute(pool, chat_id=999, user_id=999, muted_until=123)

    count = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = $1 AND user_id = $2",
        999,
        999,
    )
    assert count == 0, "set_mute must not create a row for a missing user"


async def test_get_mute_existing(clean_db):
    """get_mute must return the stored muted_until for an existing user."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await pool.execute(
        "UPDATE users SET muted_until = 222 WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )

    value = await get_mute(pool, chat_id=100, user_id=42)

    assert value == 222, "get_mute must return the stored muted_until"


async def test_get_mute_nonexistent(clean_db):
    """get_mute for a missing user must return 0."""
    pool = clean_db

    value = await get_mute(pool, chat_id=999, user_id=999)

    assert value == 0, "get_mute must return default 0 for a missing user"


async def test_clear_mute(clean_db):
    """clear_mute must reset muted_until to 0 for an existing user."""
    pool = clean_db

    await add_or_update_user(
        pool, chat_id=100, user_id=42, username="alice", first_name="Alice"
    )
    await pool.execute(
        "UPDATE users SET muted_until = 222 WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )

    await clear_mute(pool, chat_id=100, user_id=42)

    row = await pool.fetchval(
        "SELECT muted_until FROM users WHERE chat_id = $1 AND user_id = $2",
        100,
        42,
    )
    assert row == 0, "clear_mute must reset muted_until to 0"

    value = await get_mute(pool, chat_id=100, user_id=42)
    assert value == 0, "get_mute must reflect the reset value"


async def test_migrate_chat_id_old_has_data_new_empty(clean_db):
    """Scenario A: old chat has data, new chat empty. All data moves."""
    pool = clean_db

    # Seed data in old chat (chat_id=100)
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Alice', 5000, 'both', 100)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 43, 'bob', 'Bob', 6000, 'dm_only', 200)"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES (100, 7000)"
    )
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) VALUES (100, TRUE, FALSE, 8000)"
    )
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 100)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    # users moved to new chat
    count_old_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 100"
    )
    assert count_old_users == 0, "old users must be deleted"
    rows_new_users = await pool.fetch(
        "SELECT user_id, username, first_name, last_seen, mode, muted_until "
        "FROM users WHERE chat_id = 200"
    )
    assert len(rows_new_users) == 2

    # cooldown moved
    count_old_cooldown = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_cooldown WHERE chat_id = 100"
    )
    assert count_old_cooldown == 0
    row_cooldown = await pool.fetchrow(
        "SELECT last_convene_at FROM convene_cooldown WHERE chat_id = 200"
    )
    assert row_cooldown is not None
    assert row_cooldown["last_convene_at"] == 7000

    # state moved
    count_old_state = await pool.fetchval(
        "SELECT COUNT(*) FROM convene_state WHERE chat_id = 100"
    )
    assert count_old_state == 0
    row_state = await pool.fetchrow(
        "SELECT active, stopped, started_at FROM convene_state WHERE chat_id = 200"
    )
    assert row_state is not None
    assert row_state["active"] is True
    assert row_state["stopped"] is False
    assert row_state["started_at"] == 8000

    # exceptions moved
    count_old_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = 100"
    )
    assert count_old_exceptions == 0
    rows_exceptions = await pool.fetch(
        "SELECT user_id, chat_id FROM global_mute_chat_exceptions"
    )
    assert [(r["user_id"], r["chat_id"]) for r in rows_exceptions] == [(42, 200)]


async def test_migrate_chat_id_both_have_data(clean_db):
    """Scenario B: both chats have data. Verify all merge rules."""
    pool = clean_db

    # Source (old_chat_id=100) user
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Old Alice', 5000, 'dm_only', 200)"
    )
    # Target (new_chat_id=200) user with same user_id
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, 'Alice Target', 'Target Alice', 3000, 'both', 100)"
    )

    # Source cooldown
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES (100, 5000)"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES (200, 4000)"
    )
    # Target state (active=TRUE)
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (200, TRUE, FALSE, 1111)"
    )
    # Source state (stopped=TRUE)
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (100, FALSE, TRUE, 2222)"
    )

    # Exceptions: source has (42, 100)
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 100)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    # users merge: username from target (not NULL), first_name from source (source last_seen=5000 > target last_seen=3000),
    # last_seen = GREATEST(3000, 5000) = 5000, mode: target='both' so take source mode='dm_only',
    # muted_until = GREATEST(100, 200) = 200
    row = await pool.fetchrow(
        "SELECT username, first_name, last_seen, mode, muted_until "
        "FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert row is not None
    assert row["username"] == "Alice Target", "username from target (not NULL)"
    assert row["first_name"] == "Old Alice", "first_name from source (source last_seen > target last_seen)"
    assert row["last_seen"] == 5000, "last_seen = GREATEST"
    assert row["mode"] == "dm_only", "mode from source (target.mode='both')"
    assert row["muted_until"] == 200, "muted_until = GREATEST"

    # old users deleted
    count_old_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 100"
    )
    assert count_old_users == 0

    # cooldown: GREATEST(4000, 5000) = 5000
    cooldown_row = await pool.fetchrow(
        "SELECT last_convene_at FROM convene_cooldown WHERE chat_id = 200"
    )
    assert cooldown_row is not None
    assert cooldown_row["last_convene_at"] == 5000

    # state: active OR, stopped OR, started_at from target (target active=TRUE)
    state_row = await pool.fetchrow(
        "SELECT active, stopped, started_at FROM convene_state WHERE chat_id = 200"
    )
    assert state_row is not None
    assert state_row["active"] is True, "active = OR"
    assert state_row["stopped"] is True, "stopped = OR (source TRUE OR target FALSE)"
    assert state_row["started_at"] == 1111, "started_at from target (target active=TRUE)"

    # exceptions: (42, 100) moved to (42, 200); target has none
    rows_exceptions = await pool.fetch(
        "SELECT user_id, chat_id FROM global_mute_chat_exceptions ORDER BY user_id, chat_id"
    )
    assert [(r["user_id"], r["chat_id"]) for r in rows_exceptions] == [(42, 200)]


async def test_migrate_chat_id_old_empty_new_has_data(clean_db):
    """Scenario C: old chat empty, new chat has data. Target unchanged."""
    pool = clean_db

    # Target user
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, 'Bob', 'Target Bob', 6000, 'chat_only', 50)"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES (200, 7000)"
    )
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) VALUES (200, FALSE, FALSE, 8000)"
    )
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 200)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    # Target data unchanged
    row = await pool.fetchrow(
        "SELECT username, first_name, last_seen, mode, muted_until "
        "FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert row is not None
    assert row["username"] == "Bob"
    assert row["first_name"] == "Target Bob"
    assert row["last_seen"] == 6000
    assert row["mode"] == "chat_only"
    assert row["muted_until"] == 50

    count_old_users = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 100"
    )
    assert count_old_users == 0

    cooldown_row = await pool.fetchrow(
        "SELECT last_convene_at FROM convene_cooldown WHERE chat_id = 200"
    )
    assert cooldown_row is not None
    assert cooldown_row["last_convene_at"] == 7000

    state_row = await pool.fetchrow(
        "SELECT active, stopped, started_at FROM convene_state WHERE chat_id = 200"
    )
    assert state_row is not None
    assert state_row["active"] is False
    assert state_row["stopped"] is False
    assert state_row["started_at"] == 8000

    count_old_exceptions = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = 100"
    )
    assert count_old_exceptions == 0


async def test_migrate_chat_id_same_chat_id(clean_db):
    """Scenario D: old_chat_id == new_chat_id must be a no-op."""
    pool = clean_db

    # Seed some data
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Alice', 5000, 'both', 100)"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES (100, 7000)"
    )
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) VALUES (100, TRUE, FALSE, 8000)"
    )
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 100)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=100)

    # Data unchanged
    count = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 100"
    )
    assert count == 1
    cooldown_row = await pool.fetchrow(
        "SELECT last_convene_at FROM convene_cooldown WHERE chat_id = 100"
    )
    assert cooldown_row is not None
    state_row = await pool.fetchrow(
        "SELECT active, stopped, started_at FROM convene_state WHERE chat_id = 100"
    )
    assert state_row is not None
    exceptions_count = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = 100"
    )
    assert exceptions_count == 1


async def test_migrate_chat_id_rollback(clean_db):
    """Scenario E: real DB error on operation #8 → full rollback of all 4 tables."""
    import asyncpg

    pool = clean_db

    # Seed source data in old chat (chat_id=100) for all 4 tables
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Alice', 5000, 'both', 100)"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES (100, 1234567890)"
    )
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (100, TRUE, FALSE, 1111111111)"
    )
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 100)"
    )

    # Seed target data in new chat (chat_id=200) to verify it remains unchanged after rollback
    # Use same user_id=42 as source so ON CONFLICT triggers on op 1 (users merge)
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, 'bob', 'Bob', 7000, 'both', 200)"
    )
    await pool.execute(
        "INSERT INTO convene_cooldown (chat_id, last_convene_at) VALUES (200, 9999999999)"
    )
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (200, FALSE, TRUE, 2222222222)"
    )

    # Create a function that always raises
    await pool.execute(
        """
        CREATE OR REPLACE FUNCTION boom()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'forced rollback';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    # Create BEFORE DELETE trigger on global_mute_chat_exceptions (fires on op 8, the last operation)
    await pool.execute(
        """
        CREATE TRIGGER trigger_migrate_rollback
        BEFORE DELETE ON global_mute_chat_exceptions
        FOR EACH ROW EXECUTE FUNCTION boom();
        """
    )

    try:
        with pytest.raises(asyncpg.PostgresError):
            await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)
    finally:
        await pool.execute(
            "DROP TRIGGER IF EXISTS trigger_migrate_rollback ON global_mute_chat_exceptions"
        )
        await pool.execute("DROP FUNCTION IF EXISTS boom()")

    # Verify rollback: source records intact in old chat
    count_users_old = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 100"
    )
    assert count_users_old == 1, "users in old chat must be unchanged after rollback"

    username_old = await pool.fetchval(
        "SELECT username FROM users WHERE chat_id = 100 AND user_id = 42"
    )
    assert username_old == 'alice', "source users username must be unchanged after rollback"

    cooldown_old_val = await pool.fetchval(
        "SELECT last_convene_at FROM convene_cooldown WHERE chat_id = 100"
    )
    assert cooldown_old_val == 1234567890, "source convene_cooldown must be unchanged after rollback"

    state_old_active = await pool.fetchval(
        "SELECT active FROM convene_state WHERE chat_id = 100"
    )
    assert state_old_active is True, "source convene_state active must be unchanged after rollback"

    state_old_stopped = await pool.fetchval(
        "SELECT stopped FROM convene_state WHERE chat_id = 100"
    )
    assert state_old_stopped is False, "source convene_state stopped must be unchanged after rollback"

    exceptions_old_count = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = 100 AND user_id = 42"
    )
    assert exceptions_old_count == 1, "source exceptions must be unchanged after rollback"

    # Verify rollback: target records unchanged in new chat
    count_users_new = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert count_users_new == 1, "target users row must exist after rollback"

    username_new = await pool.fetchval(
        "SELECT username FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert username_new == 'bob', "target users username must be unchanged after rollback"

    first_name_new = await pool.fetchval(
        "SELECT first_name FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert first_name_new == 'Bob', "target users first_name must be unchanged after rollback"

    last_seen_new = await pool.fetchval(
        "SELECT last_seen FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert last_seen_new == 7000, "target users last_seen must be unchanged after rollback"

    mode_new = await pool.fetchval(
        "SELECT mode FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert mode_new == 'both', "target users mode must be unchanged after rollback"

    muted_until_new = await pool.fetchval(
        "SELECT muted_until FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert muted_until_new == 200, "target users muted_until must be unchanged after rollback"

    cooldown_new_val = await pool.fetchval(
        "SELECT last_convene_at FROM convene_cooldown WHERE chat_id = 200"
    )
    assert cooldown_new_val == 9999999999, "target convene_cooldown must be unchanged after rollback"

    state_new_active = await pool.fetchval(
        "SELECT active FROM convene_state WHERE chat_id = 200"
    )
    assert state_new_active is False, "target convene_state active must be unchanged after rollback"

    state_new_stopped = await pool.fetchval(
        "SELECT stopped FROM convene_state WHERE chat_id = 200"
    )
    assert state_new_stopped is True, "target convene_state stopped must be unchanged after rollback"

    state_new_started_at = await pool.fetchval(
        "SELECT started_at FROM convene_state WHERE chat_id = 200"
    )
    assert state_new_started_at == 2222222222, "target convene_state started_at must be unchanged after rollback"

    # Verify no partially transferred record in global_mute_chat_exceptions for new chat
    exceptions_new_count = await pool.fetchval(
        "SELECT COUNT(*) FROM global_mute_chat_exceptions WHERE chat_id = 200 AND user_id = 42"
    )
    assert exceptions_new_count == 0, "target exceptions must not contain partially transferred record"


async def test_migrate_chat_id_merge_username_coalesce_target_null(clean_db):
    """Scenario: target username is NULL, source username is set → take source."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Alice', 5000, 'both', 0)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, NULL, 'Target Alice', 3000, 'both', 0)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    row = await pool.fetchrow(
        "SELECT username FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert row is not None
    assert row["username"] == "alice", "username COALESCE takes source when target is NULL"


async def test_migrate_chat_id_merge_username_coalesce_target_not_null(clean_db):
    """Scenario: target username is set, source username is NULL → keep target."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, NULL, 'Old Alice', 5000, 'both', 0)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, 'Target Alice', 'Target Alice', 3000, 'both', 0)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    row = await pool.fetchrow(
        "SELECT username FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert row is not None
    assert row["username"] == "Target Alice", "username COALESCE keeps target when target is not NULL"


async def test_migrate_chat_id_first_name_equal_last_seen(clean_db):
    """Scenario: source.last_seen == target.last_seen → keep target first_name."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Source First', 5000, 'both', 0)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, 'Target Alice', 'Target First', 5000, 'both', 0)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    row = await pool.fetchrow(
        "SELECT first_name FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert row is not None
    assert row["first_name"] == "Target First", "equal last_seen keeps target first_name"


async def test_migrate_chat_id_mode_target_both_takes_source(clean_db):
    """Scenario: target.mode = 'both' → take source mode."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Alice', 5000, 'dm_only', 0)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, 'Alice', 'Target', 3000, 'both', 0)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    row = await pool.fetchrow(
        "SELECT mode FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert row is not None
    assert row["mode"] == "dm_only", "mode taken from source when target.mode='both'"


async def test_migrate_chat_id_mode_target_not_both_keeps_target(clean_db):
    """Scenario: target.mode is not 'both' → keep target mode."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, 42, 'alice', 'Alice', 5000, 'chat_only', 0)"
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, 42, 'Alice', 'Target', 3000, 'dm_only', 0)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    row = await pool.fetchrow(
        "SELECT mode FROM users WHERE chat_id = 200 AND user_id = 42"
    )
    assert row is not None
    assert row["mode"] == "dm_only", "mode kept from target (target.mode not 'both')"


async def test_migrate_chat_id_muted_until_greatest(clean_db):
    """Scenario: muted_until merged via GREATEST(target.muted_until, source.muted_until).

    Case A: source.muted_until (5000) > target.muted_until (1000) → source value kept.
    Case B: target.muted_until (5000) > source.muted_until (1000) → target value kept.
    Both use the same user_id=42 so the ON CONFLICT merge path is exercised.
    """
    pool = clean_db
    USER_ID = 42

    # --- Case A: source.muted_until (5000) > target.muted_until (1000) ---
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, $1, 'alice', 'Alice', 5000, 'both', 5000)",
        USER_ID,
    )
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (200, $1, 'Alice', 'Target', 3000, 'both', 1000)",
        USER_ID,
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    target_row = await pool.fetchrow(
        "SELECT muted_until FROM users WHERE chat_id = 200 AND user_id = $1",
        USER_ID,
    )
    assert target_row is not None
    assert target_row["muted_until"] == 5000, (
        "source.muted_until (5000) must win when greater than target.muted_until (1000)"
    )

    old_count = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 100 AND user_id = $1",
        USER_ID,
    )
    assert old_count == 0, "source user must be moved to the new chat"

    # --- Case B: target.muted_until (5000) > source.muted_until (1000) ---
    # Target still holds 5000 from Case A; re-seed the source with a lower value.
    await pool.execute(
        "INSERT INTO users (chat_id, user_id, username, first_name, last_seen, mode, muted_until) "
        "VALUES (100, $1, 'alice', 'Alice', 5000, 'both', 1000)",
        USER_ID,
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    target_row = await pool.fetchrow(
        "SELECT muted_until FROM users WHERE chat_id = 200 AND user_id = $1",
        USER_ID,
    )
    assert target_row is not None
    assert target_row["muted_until"] == 5000, (
        "target.muted_until (5000) must win when greater than source.muted_until (1000)"
    )

    old_count = await pool.fetchval(
        "SELECT COUNT(*) FROM users WHERE chat_id = 100 AND user_id = $1",
        USER_ID,
    )
    assert old_count == 0, "source user must be moved to the new chat"


async def test_migrate_chat_id_state_started_at_target_active(clean_db):
    """Scenario: target state active=TRUE → started_at from target."""
    pool = clean_db

    # Source state
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (100, FALSE, TRUE, 2222)"
    )
    # Target state
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (200, TRUE, FALSE, 1111)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    row = await pool.fetchrow(
        "SELECT started_at FROM convene_state WHERE chat_id = 200"
    )
    assert row is not None
    assert row["started_at"] == 1111, "started_at from target (target active=TRUE)"


async def test_migrate_chat_id_state_started_at_target_inactive(clean_db):
    """Scenario: target state active=FALSE → started_at from source."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (100, TRUE, FALSE, 2222)"
    )
    await pool.execute(
        "INSERT INTO convene_state (chat_id, active, stopped, started_at) "
        "VALUES (200, FALSE, FALSE, 1111)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    row = await pool.fetchrow(
        "SELECT started_at FROM convene_state WHERE chat_id = 200"
    )
    assert row is not None
    assert row["started_at"] == 2222, "started_at from source (target active=FALSE)"


async def test_migrate_chat_id_exceptions_no_conflict(clean_db):
    """Scenario: exceptions move without conflict (new chat has none)."""
    pool = clean_db

    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 100)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    rows = await pool.fetch(
        "SELECT user_id, chat_id FROM global_mute_chat_exceptions"
    )
    assert [(r["user_id"], r["chat_id"]) for r in rows] == [(42, 200)]


async def test_migrate_chat_id_exceptions_with_conflict(clean_db):
    """Scenario: exceptions with conflict — conflict rows are not duplicated."""
    pool = clean_db

    # Existing exception for user 42 at new chat
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 200)"
    )
    # Source exception at old chat
    await pool.execute(
        "INSERT INTO global_mute_chat_exceptions (user_id, chat_id) VALUES (42, 100)"
    )

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    rows = await pool.fetch(
        "SELECT user_id, chat_id FROM global_mute_chat_exceptions"
    )
    assert [(r["user_id"], r["chat_id"]) for r in rows] == [(42, 200)], "conflicting row must not be duplicated"


async def test_migrate_chat_id_both_empty(clean_db):
    """Both chats empty: no data, no errors."""
    pool = clean_db

    await migrate_chat_id(pool, old_chat_id=100, new_chat_id=200)

    count_users = await pool.fetchval("SELECT COUNT(*) FROM users")
    assert count_users == 0
    count_cooldown = await pool.fetchval("SELECT COUNT(*) FROM convene_cooldown")
    assert count_cooldown == 0
    count_state = await pool.fetchval("SELECT COUNT(*) FROM convene_state")
    assert count_state == 0
    count_exceptions = await pool.fetchval("SELECT COUNT(*) FROM global_mute_chat_exceptions")
    assert count_exceptions == 0
