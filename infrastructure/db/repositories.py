import time

import asyncpg


async def add_or_update_user(
    pool: asyncpg.Pool,
    chat_id: int,
    user_id: int,
    username: str | None,
    first_name: str,
) -> None:
    async with pool.acquire() as conn:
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
            int(time.time()),
        )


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
        await conn.execute(
            """
            INSERT INTO global_mute_chat_exceptions (user_id, chat_id)
            VALUES ($1, $2)
            ON CONFLICT (user_id, chat_id) DO NOTHING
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
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO global_mute_pins (user_id, chat_id, message_id, muted_until)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (user_id) DO UPDATE SET
                chat_id = EXCLUDED.chat_id,
                message_id = EXCLUDED.message_id,
                muted_until = EXCLUDED.muted_until
            """,
            user_id,
            chat_id,
            message_id,
            muted_until,
        )


async def get_global_mute_pin(
    pool: asyncpg.Pool,
    user_id: int,
) -> dict | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT chat_id, message_id, muted_until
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


async def delete_global_mute_pin(
    pool: asyncpg.Pool,
    user_id: int,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM global_mute_pins WHERE user_id = $1",
            user_id,
        )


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
            "SELECT user_id FROM dm_users"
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
            SELECT active, stopped, started_at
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
            INSERT INTO convene_state (chat_id, active, stopped, started_at)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (chat_id) DO UPDATE SET
                active = EXCLUDED.active,
                stopped = EXCLUDED.stopped,
                started_at = EXCLUDED.started_at
            """,
            chat_id,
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
                INSERT INTO convene_state (chat_id, active, stopped, started_at)
                SELECT $1, active, stopped, started_at
                FROM convene_state
                WHERE chat_id = $2
                ON CONFLICT (chat_id) DO UPDATE SET
                    active = convene_state.active OR excluded.active,
                    stopped = convene_state.stopped OR excluded.stopped,
                    started_at = CASE
                        WHEN convene_state.active = TRUE THEN convene_state.started_at
                        ELSE excluded.started_at
                    END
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
