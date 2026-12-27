import time
from uuid import uuid4

import asyncpg


GLOBAL_MUTE_UNPIN_LEASE_SECONDS = 300
GLOBAL_MUTE_UNPIN_MAX_ATTEMPTS = 5
GLOBAL_MUTE_UNPIN_ERROR_MAX_LENGTH = 1000
GROUP_RETENTION_SECONDS = 30 * 24 * 60 * 60
GROUP_CLEANUP_BATCH_SIZE = 100


async def add_or_update_user(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
    username: str | None,
    first_name: str,
) -> None:
    async with pool.acquire() as conn:
        async with conn.transaction():
            now = int(time.time())
            await conn.execute(
                """
                INSERT INTO groups (group_id, created_at)
                VALUES ($1, $2)
                ON CONFLICT (group_id) DO NOTHING
                """,
                chat_id,
                now,
            )
            group = await conn.fetchrow(
                "SELECT group_id FROM groups WHERE group_id = $1 FOR UPDATE",
                chat_id,
            )
            if group is None:
                await conn.execute(
                    """
                    INSERT INTO groups (group_id, created_at)
                    VALUES ($1, $2)
                    ON CONFLICT (group_id) DO NOTHING
                    """,
                    chat_id,
                    now,
                )
                group = await conn.fetchrow(
                    "SELECT group_id FROM groups WHERE group_id = $1 FOR UPDATE",
                    chat_id,
                )
            if group is None:
                raise RuntimeError(
                    f"Could not lock group {chat_id} while recording its user"
                )
            await conn.execute(
                """
                INSERT INTO users (
                    chat_id, user_id, username, first_name, last_seen, mode, muted_until
                ) VALUES ($1, $2, $3, $4, $5, 'both', 0)
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    username = EXCLUDED.username,
                    first_name = EXCLUDED.first_name,
                    last_seen = EXCLUDED.last_seen
                """,
                chat_id,
                user_id,
                username or None,
                first_name,
                now,
            )


async def ensure_group(pool: asyncpg.Pool, chat_id: int) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO groups (group_id, created_at)
            VALUES ($1, $2)
            ON CONFLICT (group_id) DO NOTHING
            """,
            chat_id,
            int(time.time()),
        )


async def mark_group_departed(
    pool: asyncpg.Pool,
    chat_id: int,
    *,
    now: int | None = None,
) -> bool:
    departed_at = int(time.time()) if now is None else now
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE groups
            SET departed_at = COALESCE(departed_at, $2)
            WHERE group_id = $1
            """,
            chat_id,
            departed_at,
        )
    return result == "UPDATE 1"


async def restore_group(
    pool: asyncpg.Pool,
    chat_id: int,
    *,
    now: int | None = None,
) -> None:
    restored_at = int(time.time()) if now is None else now
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO groups (group_id, created_at, departed_at)
            VALUES ($1, $2, NULL)
            ON CONFLICT (group_id) DO UPDATE SET departed_at = NULL
            """,
            chat_id,
            restored_at,
        )


async def cleanup_expired_groups(
    pool: asyncpg.Pool,
    *,
    now: int | None = None,
) -> int:
    current_time = int(time.time()) if now is None else now
    retention_deadline = current_time - GROUP_RETENTION_SECONDS
    async with pool.acquire() as conn:
        candidates = await conn.fetch(
            """
            SELECT group_id
            FROM groups
            WHERE departed_at IS NOT NULL AND departed_at <= $1
            ORDER BY departed_at, group_id
            LIMIT $2
            """,
            retention_deadline,
            GROUP_CLEANUP_BATCH_SIZE,
        )

    deleted = 0
    for candidate in candidates:
        chat_id = candidate["group_id"]
        async with pool.acquire() as conn:
            async with conn.transaction():
                group = await conn.fetchrow(
                    """
                    SELECT group_id
                    FROM groups
                    WHERE group_id = $1
                      AND departed_at IS NOT NULL
                      AND departed_at <= $2
                    FOR UPDATE
                    """,
                    chat_id,
                    retention_deadline,
                )
                if group is None:
                    continue

                await conn.execute("DELETE FROM users WHERE chat_id = $1", chat_id)
                await conn.execute(
                    "DELETE FROM convene_cooldown WHERE chat_id = $1", chat_id
                )
                await conn.execute(
                    "DELETE FROM convene_state WHERE chat_id = $1", chat_id
                )
                await conn.execute(
                    "DELETE FROM global_mute_chat_exceptions WHERE chat_id = $1",
                    chat_id,
                )
                result = await conn.execute(
                    """
                    DELETE FROM groups
                    WHERE group_id = $1
                      AND departed_at IS NOT NULL
                      AND departed_at <= $2
                    """,
                    chat_id,
                    retention_deadline,
                )
                deleted += int(result.endswith("1"))
    return deleted


async def remove_user(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM users WHERE chat_id = $1 AND user_id = $2",
            chat_id,
            user_id,
        )


async def remove_chat(
    pool: asyncpg.Pool,
    chat_id: int,
) -> None:
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "DELETE FROM users WHERE chat_id = $1", chat_id
            )
            await conn.execute(
                "DELETE FROM convene_cooldown WHERE chat_id = $1", chat_id
            )
            await conn.execute(
                "DELETE FROM convene_state WHERE chat_id = $1", chat_id
            )
            await conn.execute(
                "DELETE FROM global_mute_chat_exceptions WHERE chat_id = $1", chat_id
            )


async def get_users_for_chat(
    pool: asyncpg.Pool,
    chat_id: int,
) -> list[dict]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT chat_id, user_id, username, first_name, last_seen, mode, muted_until
            FROM users
            WHERE chat_id = $1
            ORDER BY last_seen ASC, user_id ASC
            """,
            chat_id,
        )
    return [dict(row) for row in rows]


async def get_user_chats(
    pool: asyncpg.Pool,
    user_id: int,
) -> list[dict]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT chat_id, mode, muted_until
            FROM users
            WHERE user_id = $1
            ORDER BY chat_id ASC
            """,
            user_id,
        )
    return [dict(row) for row in rows]


async def get_user_count(
    pool: asyncpg.Pool,
    chat_id: int,
) -> int:
    async with pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT COUNT(*) FROM users WHERE chat_id = $1", chat_id
        )
    return int(count)


async def set_user_mode(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
    mode: str,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET mode = $1 WHERE chat_id = $2 AND user_id = $3",
            mode,
            chat_id,
            user_id,
        )


async def get_user_mode(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
) -> str:
    async with pool.acquire() as conn:
        mode = await conn.fetchval(
            "SELECT mode FROM users WHERE chat_id = $1 AND user_id = $2",
            chat_id,
            user_id,
        )
    return mode if mode is not None else "both"


async def get_active_module(pool: asyncpg.Pool, user_id: int) -> str:
    async with pool.acquire() as conn:
        active_module = await conn.fetchval(
            """
            SELECT active_module
            FROM user_module_preferences
            WHERE user_id = $1
            """,
            user_id,
        )
    return active_module if active_module is not None else "zovbot"


async def set_active_module(
    pool: asyncpg.Pool,
    user_id: int,
    active_module: str,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO user_module_preferences (user_id, active_module)
            VALUES ($1, $2)
            ON CONFLICT (user_id) DO UPDATE
            SET active_module = EXCLUDED.active_module
            """,
            user_id,
            active_module,
        )


async def set_global_mute(
    pool: asyncpg.Pool,
    user_id: int,
    muted_until: int,
) -> None:
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO global_mutes (user_id, muted_until)
                VALUES ($1, $2)
                ON CONFLICT (user_id) DO UPDATE SET
                    muted_until = EXCLUDED.muted_until
                """,
                user_id,
                muted_until,
            )
            await conn.execute(
                "DELETE FROM global_mute_chat_exceptions WHERE user_id = $1",
                user_id,
            )


async def get_global_mute(
    pool: asyncpg.Pool,
    user_id: int,
) -> int:
    async with pool.acquire() as conn:
        row = await conn.fetchval(
            "SELECT muted_until FROM global_mutes WHERE user_id = $1",
            user_id,
        )
    return row if row is not None else 0


async def clear_global_mute(
    pool: asyncpg.Pool,
    user_id: int,
) -> None:
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "DELETE FROM global_mutes WHERE user_id = $1",
                user_id,
            )
            await conn.execute(
                "DELETE FROM global_mute_chat_exceptions WHERE user_id = $1",
                user_id,
            )


async def clear_global_mute_for_chat(
    pool: asyncpg.Pool,
    user_id: int,
    chat_id: int,
) -> None:
    async with pool.acquire() as conn:
        async with conn.transaction():
            group = await conn.fetchrow(
                "SELECT group_id FROM groups WHERE group_id = $1 FOR UPDATE",
                chat_id,
            )
            if group is None:
                raise LookupError(
                    f"Cannot add global mute exception for unknown group {chat_id}"
                )
            await conn.execute(
                """
                INSERT INTO global_mute_chat_exceptions (user_id, chat_id)
                VALUES ($1, $2)
                ON CONFLICT (user_id, chat_id) DO NOTHING
                """,
                user_id,
                chat_id,
            )


async def remove_global_mute_for_chat(
    pool: asyncpg.Pool,
    user_id: int,
    chat_id: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            DELETE FROM global_mute_chat_exceptions
            WHERE user_id = $1 AND chat_id = $2
            """,
            user_id,
            chat_id,
        )


async def is_global_mute_cleared_for_chat(
    pool: asyncpg.Pool,
    user_id: int,
    chat_id: int,
) -> bool:
    async with pool.acquire() as conn:
        row = await conn.fetchval(
            """
            SELECT 1
            FROM global_mute_chat_exceptions
            WHERE user_id = $1 AND chat_id = $2
            """,
            user_id,
            chat_id,
        )
    return row is not None


async def set_global_mute_pin(
    pool: asyncpg.Pool,
    user_id: int,
    chat_id: int,
    message_id: int,
    muted_until: int,
    operation_id: str | None = None,
) -> None:
    effective_operation_id = operation_id or f"legacy:{user_id}"
    now = int(time.time())
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO global_mute_unpin_operations (
                    operation_id, user_id, chat_id, message_id,
                    muted_until, next_attempt_at, created_at
                ) VALUES ($1, $2, $3, $4, $5, $5, $6)
                ON CONFLICT (operation_id) DO UPDATE SET
                    user_id = EXCLUDED.user_id,
                    chat_id = EXCLUDED.chat_id,
                    message_id = EXCLUDED.message_id,
                    muted_until = EXCLUDED.muted_until,
                    next_attempt_at = EXCLUDED.next_attempt_at,
                    status = 'pending',
                    processing_at = NULL
                """,
                effective_operation_id,
                user_id,
                chat_id,
                message_id,
                muted_until,
                now,
            )
            await conn.execute(
                """
                INSERT INTO global_mute_pins (
                    user_id, chat_id, message_id, muted_until, operation_id
                ) VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (user_id) DO UPDATE SET
                    chat_id = EXCLUDED.chat_id,
                    message_id = EXCLUDED.message_id,
                    muted_until = EXCLUDED.muted_until,
                    operation_id = EXCLUDED.operation_id
                """,
                user_id,
                chat_id,
                message_id,
                muted_until,
                effective_operation_id,
            )


async def get_global_mute_pin(
    pool: asyncpg.Pool,
    user_id: int,
) -> dict | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT chat_id, message_id, muted_until, operation_id
            FROM global_mute_pins
            WHERE user_id = $1
            """,
            user_id,
        )
    return dict(row) if row is not None else None


async def get_pending_global_mute_pins(
    pool: asyncpg.Pool,
) -> list[dict]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT user_id, chat_id, message_id, muted_until
            FROM global_mute_pins
            """
        )
    return [dict(r) for r in rows]


async def get_current_global_mute_pin(
    pool: asyncpg.Pool,
    user_id: int,
) -> dict | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT user_id, chat_id, message_id, muted_until, operation_id
            FROM global_mute_pins
            WHERE user_id = $1
            """,
            user_id,
        )
    return dict(row) if row is not None else None


async def delete_global_mute_pin(
    pool: asyncpg.Pool,
    user_id: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM global_mute_pins WHERE user_id = $1",
            user_id,
        )


async def create_global_mute_unpin_operation(
    pool: asyncpg.Pool,
    operation_id: str,
    user_id: int,
    chat_id: int,
    message_id: int,
    muted_until: int,
    *,
    now: int | None = None,
) -> None:
    created_at = int(time.time()) if now is None else now
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO global_mute_unpin_operations (
                    operation_id, user_id, chat_id, message_id,
                    muted_until, next_attempt_at, created_at
                ) VALUES ($1, $2, $3, $4, $5, $5, $6)
                """,
                operation_id,
                user_id,
                chat_id,
                message_id,
                muted_until,
                created_at,
            )
            await conn.execute(
                """
                INSERT INTO global_mute_pins (
                    user_id, chat_id, message_id, muted_until, operation_id
                ) VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (user_id) DO UPDATE SET
                    chat_id = EXCLUDED.chat_id,
                    message_id = EXCLUDED.message_id,
                    muted_until = EXCLUDED.muted_until,
                    operation_id = EXCLUDED.operation_id
                """,
                user_id,
                chat_id,
                message_id,
                muted_until,
                operation_id,
            )


async def create_global_mute_unpin_operation_for_user(
    pool: asyncpg.Pool,
    user_id: int,
    chat_id: int,
    message_id: int,
    muted_until: int,
    *,
    now: int | None = None,
) -> str:
    operation_id = str(uuid4())
    await create_global_mute_unpin_operation(
        pool,
        operation_id,
        user_id,
        chat_id,
        message_id,
        muted_until,
        now=now,
    )
    return operation_id


async def delete_pending_global_mute_unpin_operation(
    pool: asyncpg.Pool,
    operation_id: str,
) -> bool:
    async with pool.acquire() as conn:
        async with conn.transaction():
            operation = await conn.fetchrow(
                """
                SELECT user_id
                FROM global_mute_unpin_operations
                WHERE operation_id = $1 AND status = 'pending'
                FOR UPDATE
                """,
                operation_id,
            )
            if operation is None:
                return False
            await conn.execute(
                "DELETE FROM global_mute_unpin_operations WHERE operation_id = $1",
                operation_id,
            )
            await conn.execute(
                "DELETE FROM global_mute_pins WHERE user_id = $1 AND operation_id = $2",
                operation["user_id"],
                operation_id,
            )
    return True


async def get_global_mute_unpin_operation(
    pool: asyncpg.Pool,
    operation_id: str,
) -> dict | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT operation_id, user_id, chat_id, message_id, muted_until,
                   next_attempt_at, created_at, status, processing_at,
                   attempt_count, last_error, failed_at
            FROM global_mute_unpin_operations
            WHERE operation_id = $1
            """,
            operation_id,
        )
    return dict(row) if row is not None else None


async def get_pending_global_mute_unpin_operations(
    pool: asyncpg.Pool,
) -> list[dict]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT operation_id, user_id, chat_id, message_id, muted_until,
                   next_attempt_at, created_at, status, processing_at,
                   attempt_count, last_error, failed_at
            FROM global_mute_unpin_operations
            WHERE status = 'pending'
            ORDER BY next_attempt_at, operation_id
            """
        )
    return [dict(row) for row in rows]


async def get_pending_global_mute_unpin_operations_for_user(
    pool: asyncpg.Pool,
    user_id: int,
) -> list[dict]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT operation_id, user_id, chat_id, message_id, muted_until,
                   next_attempt_at, created_at, status, processing_at,
                   attempt_count, last_error, failed_at
            FROM global_mute_unpin_operations
            WHERE user_id = $1 AND status = 'pending'
            ORDER BY next_attempt_at, operation_id
            """,
            user_id,
        )
    return [dict(row) for row in rows]


async def update_global_mute_unpin_next_attempt(
    pool: asyncpg.Pool,
    operation_id: str,
    next_attempt_at: int,
) -> bool:
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE global_mute_unpin_operations
            SET next_attempt_at = $2
            WHERE operation_id = $1 AND status = 'pending'
            """,
            operation_id,
            next_attempt_at,
        )
    return result == "UPDATE 1"


async def claim_global_mute_unpin_operation(
    pool: asyncpg.Pool,
    operation_id: str,
    *,
    now: int | None = None,
    lease_seconds: int = GLOBAL_MUTE_UNPIN_LEASE_SECONDS,
    max_attempts: int = GLOBAL_MUTE_UNPIN_MAX_ATTEMPTS,
) -> dict | None:
    current_time = int(time.time()) if now is None else now
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE global_mute_unpin_operations
            SET status = 'processing', processing_at = $2,
                attempt_count = attempt_count + 1
            WHERE operation_id = $1
              AND attempt_count < $4
              AND (
                    (status = 'pending' AND next_attempt_at <= $2)
                    OR (
                        status = 'processing'
                        AND processing_at <= $2 - $3
                    )
                  )
            RETURNING operation_id, user_id, chat_id, message_id, muted_until,
                      next_attempt_at, created_at, status, processing_at,
                      attempt_count, last_error, failed_at
            """,
            operation_id,
            current_time,
            lease_seconds,
            max_attempts,
        )
    return dict(row) if row is not None else None


async def recover_expired_global_mute_unpin_operations(
    pool: asyncpg.Pool,
    *,
    now: int | None = None,
    lease_seconds: int = GLOBAL_MUTE_UNPIN_LEASE_SECONDS,
) -> int:
    current_time = int(time.time()) if now is None else now
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE global_mute_unpin_operations
            SET status = 'pending', processing_at = NULL,
                next_attempt_at = LEAST(next_attempt_at, $1::BIGINT)
            WHERE status = 'processing'
              AND processing_at <= $1::BIGINT - $2::BIGINT
            """,
            current_time,
            lease_seconds,
        )
    return int(result.split()[-1])


async def return_global_mute_unpin_operation_to_pending(
    pool: asyncpg.Pool,
    operation_id: str,
    processing_at: int,
    next_attempt_at: int,
    error: str,
    *,
    max_attempts: int = GLOBAL_MUTE_UNPIN_MAX_ATTEMPTS,
    now: int | None = None,
) -> bool:
    current_time = int(time.time()) if now is None else now
    diagnostic = error[:GLOBAL_MUTE_UNPIN_ERROR_MAX_LENGTH]
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE global_mute_unpin_operations
            SET status = CASE WHEN attempt_count >= $4 THEN 'failed' ELSE 'pending' END,
                processing_at = NULL,
                next_attempt_at = $3,
                last_error = $5,
                failed_at = CASE WHEN attempt_count >= $4 THEN $6::BIGINT ELSE NULL END
            WHERE operation_id = $1
              AND status = 'processing'
              AND processing_at = $2
            """,
            operation_id,
            processing_at,
            next_attempt_at,
            max_attempts,
            diagnostic,
            current_time,
        )
    return result == "UPDATE 1"


async def fail_global_mute_unpin_operation(
    pool: asyncpg.Pool,
    operation_id: str,
    processing_at: int,
    error: str,
    *,
    now: int | None = None,
) -> bool:
    failed_at = int(time.time()) if now is None else now
    diagnostic = error[:GLOBAL_MUTE_UNPIN_ERROR_MAX_LENGTH]
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE global_mute_unpin_operations
            SET status = 'failed', processing_at = NULL,
                failed_at = $3, last_error = $4
            WHERE operation_id = $1
              AND status = 'processing'
              AND processing_at = $2
            """,
            operation_id,
            processing_at,
            failed_at,
            diagnostic,
        )
    return result == "UPDATE 1"


async def complete_global_mute_unpin_operation(
    pool: asyncpg.Pool,
    operation_id: str,
    processing_at: int,
) -> bool:
    async with pool.acquire() as conn:
        async with conn.transaction():
            operation = await conn.fetchrow(
                """
                SELECT user_id
                FROM global_mute_unpin_operations
                WHERE operation_id = $1
                  AND status = 'processing'
                  AND processing_at = $2
                FOR UPDATE
                """,
                operation_id,
                processing_at,
            )
            if operation is None:
                return False
            await conn.execute(
                """
                DELETE FROM global_mute_unpin_operations
                WHERE operation_id = $1
                """,
                operation_id,
            )
            await conn.execute(
                """
                DELETE FROM global_mute_pins
                WHERE user_id = $1 AND operation_id = $2
                """,
                operation["user_id"],
                operation_id,
            )
    return True


async def add_dm_user(
    pool: asyncpg.Pool,
    user_id: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO dm_users (user_id, dm_enabled)
            VALUES ($1, TRUE)
            ON CONFLICT (user_id) DO UPDATE SET
                dm_enabled = TRUE
            """,
            user_id,
        )


async def get_dm_user_ids(
    pool: asyncpg.Pool,
) -> list[int]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT user_id FROM dm_users WHERE dm_enabled = TRUE"
        )
    return [row["user_id"] for row in rows]


async def get_convene_cooldown(
    pool: asyncpg.Pool,
    chat_id: int,
) -> int:
    async with pool.acquire() as conn:
        row = await conn.fetchval(
            "SELECT last_convene_at FROM convene_cooldown WHERE chat_id = $1",
            chat_id,
        )
    return row if row is not None else 0


async def set_convene_cooldown(
    pool: asyncpg.Pool,
    chat_id: int,
    last_convene_at: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO convene_cooldown (chat_id, last_convene_at)
            VALUES ($1, $2)
            ON CONFLICT (chat_id) DO UPDATE SET
                last_convene_at = EXCLUDED.last_convene_at
            """,
            chat_id,
            last_convene_at,
        )


async def get_convene_state(
    pool: asyncpg.Pool,
    chat_id: int,
) -> dict | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT active, stopped, started_at, run_id, updated_at
            FROM convene_state
            WHERE chat_id = $1
            """,
            chat_id,
        )
    return dict(row) if row is not None else None


async def set_convene_state(
    pool: asyncpg.Pool,
    chat_id: int,
    active: bool,
    stopped: bool,
    started_at: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO convene_state (
                chat_id, run_id, active, stopped, started_at, updated_at
            ) VALUES ($1, $2, $3, $4, $5, $5)
            ON CONFLICT (chat_id) DO UPDATE SET
                active = EXCLUDED.active,
                stopped = EXCLUDED.stopped,
                started_at = EXCLUDED.started_at,
                updated_at = EXCLUDED.updated_at
            """,
            chat_id,
            uuid4().hex,
            active,
            stopped,
            started_at,
        )


async def update_convene_state(
    pool: asyncpg.Pool,
    chat_id: int,
    active: bool | None = None,
    stopped: bool | None = None,
) -> None:
    async with pool.acquire() as conn:
        set_parts = []
        values = []

        if active is not None:
            set_parts.append("active = $%d" % (len(values) + 1))
            values.append(active)

        if stopped is not None:
            set_parts.append("stopped = $%d" % (len(values) + 1))
            values.append(stopped)

        if not set_parts:
            return  # Both None — ничего не делаем

        values.append(chat_id)
        set_clause = ", ".join(set_parts)

        query = "UPDATE convene_state SET %s WHERE chat_id = $%d" % (set_clause, len(values))
        await conn.execute(query, *values)


async def try_start_convene(
    pool: asyncpg.Pool,
    chat_id: int,
    now: int | None = None,
    cooldown_seconds: int = 60,
    run_id: str | None = None,
) -> dict:
    """Atomically claim a Convene run for one Telegram group.

    The group row is the serialization point for all Convene state changes.
    No external operation is performed while this transaction is open.
    """
    now = int(time.time()) if now is None else now
    run_id = run_id or uuid4().hex

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO groups (group_id, created_at)
                VALUES ($1, $2)
                ON CONFLICT (group_id) DO NOTHING
                """,
                chat_id,
                now,
            )
            await conn.fetchrow(
                "SELECT group_id FROM groups WHERE group_id = $1 FOR UPDATE",
                chat_id,
            )

            state = await conn.fetchrow(
                """
                SELECT active, stopped, run_id
                FROM convene_state
                WHERE chat_id = $1
                FOR UPDATE
                """,
                chat_id,
            )
            if state and state["active"]:
                return {
                    "status": "already_active",
                    "run_id": state["run_id"],
                }

            last_convene_at = await conn.fetchval(
                """
                SELECT last_convene_at
                FROM convene_cooldown
                WHERE chat_id = $1
                FOR UPDATE
                """,
                chat_id,
            )
            last_convene_at = 0 if last_convene_at is None else int(last_convene_at)
            remaining = cooldown_seconds - (now - last_convene_at)
            if remaining > 0:
                return {
                    "status": "cooldown",
                    "remaining": remaining,
                }

            await conn.execute(
                """
                INSERT INTO convene_state (
                    chat_id, run_id, active, stopped, started_at, updated_at
                ) VALUES ($1, $2, TRUE, FALSE, $3, $3)
                ON CONFLICT (chat_id) DO UPDATE SET
                    run_id = EXCLUDED.run_id,
                    active = TRUE,
                    stopped = FALSE,
                    started_at = EXCLUDED.started_at,
                    updated_at = EXCLUDED.updated_at
                """,
                chat_id,
                run_id,
                now,
            )
            await conn.execute(
                """
                INSERT INTO convene_cooldown (chat_id, last_convene_at)
                VALUES ($1, $2)
                ON CONFLICT (chat_id) DO UPDATE SET
                    last_convene_at = EXCLUDED.last_convene_at
                """,
                chat_id,
                now,
            )

    return {
        "status": "started",
        "run_id": run_id,
        "started_at": now,
    }


async def stop_convene(pool: asyncpg.Pool, chat_id: int) -> str:
    """Request stop for the current active Convene run."""
    now = int(time.time())

    async with pool.acquire() as conn:
        async with conn.transaction():
            group_exists = await conn.fetchval(
                """
                SELECT 1
                FROM groups
                WHERE group_id = $1
                FOR UPDATE
                """,
                chat_id,
            )
            if group_exists is None:
                return "inactive"

            state = await conn.fetchrow(
                """
                SELECT active, stopped
                FROM convene_state
                WHERE chat_id = $1
                FOR UPDATE
                """,
                chat_id,
            )
            if not state or not state["active"]:
                return "inactive"
            if state["stopped"]:
                return "already_stopped"

            await conn.execute(
                """
                UPDATE convene_state
                SET stopped = TRUE, updated_at = $2
                WHERE chat_id = $1 AND active = TRUE
                """,
                chat_id,
                now,
            )

    return "stopped"


async def finalize_convene(
    pool: asyncpg.Pool,
    chat_id: int,
    run_id: str,
) -> str:
    """Finalize only the active run that owns the state row."""
    now = int(time.time())

    async with pool.acquire() as conn:
        async with conn.transaction():
            group_exists = await conn.fetchval(
                """
                SELECT 1
                FROM groups
                WHERE group_id = $1
                FOR UPDATE
                """,
                chat_id,
            )
            if group_exists is None:
                return "ignored"

            await conn.fetchrow(
                """
                SELECT chat_id
                FROM convene_state
                WHERE chat_id = $1
                FOR UPDATE
                """,
                chat_id,
            )
            result = await conn.execute(
                """
                UPDATE convene_state
                SET active = FALSE, updated_at = $3
                WHERE chat_id = $1 AND run_id = $2 AND active = TRUE
                """,
                chat_id,
                run_id,
                now,
            )

    return "finalized" if result.endswith("1") else "ignored"


async def set_mute(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
    muted_until: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET muted_until = $1 WHERE chat_id = $2 AND user_id = $3",
            muted_until,
            chat_id,
            user_id,
        )


async def get_mute(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
) -> int:
    async with pool.acquire() as conn:
        row = await conn.fetchval(
            "SELECT muted_until FROM users WHERE chat_id = $1 AND user_id = $2",
            chat_id,
            user_id,
        )
    return row if row is not None else 0


async def clear_mute(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
) -> None:
    await set_mute(pool, chat_id, user_id, 0)


async def migrate_chat_id(
    pool: asyncpg.Pool,
    old_chat_id: int,
    new_chat_id: int,
) -> None:
    if old_chat_id == new_chat_id:
        return

    async with pool.acquire() as conn:
        async with conn.transaction():
            current_time = int(time.time())
            await conn.execute(
                """
                INSERT INTO groups (group_id, created_at)
                VALUES ($1, $2)
                ON CONFLICT (group_id) DO NOTHING
                """,
                new_chat_id,
                current_time,
            )
            group_ids = sorted({old_chat_id, new_chat_id})
            await conn.fetch(
                """
                SELECT group_id
                FROM groups
                WHERE group_id = ANY($1::BIGINT[])
                ORDER BY group_id
                FOR UPDATE
                """,
                group_ids,
            )

            state_rows = await conn.fetch(
                """
                SELECT chat_id, active, stopped, run_id, started_at, updated_at
                FROM convene_state
                WHERE chat_id = ANY($1::BIGINT[])
                FOR UPDATE
                """,
                group_ids,
            )
            states_by_chat = {row["chat_id"]: row for row in state_rows}
            old_state = states_by_chat.get(old_chat_id)
            new_state = states_by_chat.get(new_chat_id)
            if (
                old_state
                and new_state
                and old_state["active"]
                and new_state["active"]
                and old_state["run_id"] != new_state["run_id"]
            ):
                raise RuntimeError(
                    "Cannot migrate chat IDs with two different active Convene runs"
                )

            # 1. Перенести users с merge-правилами
            await conn.execute(
                """
                INSERT INTO users (
                    chat_id, user_id, username, first_name, last_seen, mode, muted_until
                )
                SELECT $1, user_id, username, first_name, last_seen, mode, muted_until
                FROM users
                WHERE chat_id = $2
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    username = COALESCE(users.username, excluded.username),
                    first_name = CASE
                        WHEN excluded.last_seen > users.last_seen
                        THEN excluded.first_name
                        ELSE users.first_name
                    END,
                    last_seen = GREATEST(users.last_seen, excluded.last_seen),
                    mode = CASE
                        WHEN users.mode = 'both' THEN excluded.mode
                        ELSE users.mode
                    END,
                    muted_until = GREATEST(users.muted_until, excluded.muted_until)
                """,
                new_chat_id,
                old_chat_id,
            )

            # 2. Удалить users со старым chat_id
            await conn.execute(
                "DELETE FROM users WHERE chat_id = $1",
                old_chat_id,
            )

            # 3. Перенести convene_cooldown с GREATEST
            await conn.execute(
                """
                INSERT INTO convene_cooldown (chat_id, last_convene_at)
                SELECT $1, last_convene_at
                FROM convene_cooldown
                WHERE chat_id = $2
                ON CONFLICT (chat_id) DO UPDATE SET
                    last_convene_at = GREATEST(convene_cooldown.last_convene_at, excluded.last_convene_at)
                """,
                new_chat_id,
                old_chat_id,
            )

            # 4. Удалить convene_cooldown со старым chat_id
            await conn.execute(
                "DELETE FROM convene_cooldown WHERE chat_id = $1",
                old_chat_id,
            )

            # 5. Перенести convene_state с merge active/stoped и started_at
            await conn.execute(
                """
                INSERT INTO convene_state (
                    chat_id, run_id, active, stopped, started_at, updated_at
                )
                SELECT $1, run_id, active, stopped, started_at, updated_at
                FROM convene_state
                WHERE chat_id = $2
                ON CONFLICT (chat_id) DO UPDATE SET
                    run_id = CASE
                        WHEN convene_state.active THEN convene_state.run_id
                        ELSE excluded.run_id
                    END,
                    active = convene_state.active OR excluded.active,
                    stopped = convene_state.stopped OR excluded.stopped,
                    started_at = CASE
                        WHEN convene_state.active = TRUE THEN convene_state.started_at
                        ELSE excluded.started_at
                    END,
                    updated_at = GREATEST(convene_state.updated_at, excluded.updated_at)
                """,
                new_chat_id,
                old_chat_id,
            )

            # 6. Удалить convene_state со старым chat_id
            await conn.execute(
                "DELETE FROM convene_state WHERE chat_id = $1",
                old_chat_id,
            )

            # 7. Перенести global_mute_chat_exceptions с DO NOTHING
            await conn.execute(
                """
                INSERT INTO global_mute_chat_exceptions (user_id, chat_id)
                SELECT user_id, $1
                FROM global_mute_chat_exceptions
                WHERE chat_id = $2
                ON CONFLICT (user_id, chat_id) DO NOTHING
                """,
                new_chat_id,
                old_chat_id,
            )

            # 8. Удалить global_mute_chat_exceptions со старым chat_id
            await conn.execute(
                "DELETE FROM global_mute_chat_exceptions WHERE chat_id = $1",
                old_chat_id,
            )
            await conn.execute(
                "DELETE FROM groups WHERE group_id = $1",
                old_chat_id,
            )
