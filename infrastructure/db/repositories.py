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
