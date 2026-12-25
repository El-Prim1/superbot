import asyncio

import asyncpg
import pytest

from infrastructure.db.repositories import (
    finalize_convene,
    get_convene_cooldown,
    get_convene_state,
    stop_convene,
    try_start_convene,
)
from tests.integration.test_schema import clean_db, pg_pool  # noqa: F401


async def test_try_start_creates_state_and_cooldown(clean_db):
    result = await try_start_convene(clean_db, chat_id=100, now=1_000)

    assert result["status"] == "started"
    assert result["run_id"]
    state = await get_convene_state(clean_db, chat_id=100)
    assert state["active"] is True
    assert state["stopped"] is False
    assert state["run_id"] == result["run_id"]
    assert state["started_at"] == 1_000
    assert state["updated_at"] == 1_000
    assert await get_convene_cooldown(clean_db, chat_id=100) == 1_000


async def test_try_start_rejects_active_state(clean_db):
    first = await try_start_convene(clean_db, chat_id=100, now=1_000)

    second = await try_start_convene(clean_db, chat_id=100, now=2_000)

    assert second == {
        "status": "already_active",
        "run_id": first["run_id"],
    }


async def test_try_start_rejects_active_cooldown(clean_db):
    await try_start_convene(clean_db, chat_id=100, now=1_000)
    await finalize_convene(clean_db, chat_id=100, run_id=(await get_convene_state(clean_db, 100))["run_id"])

    result = await try_start_convene(clean_db, chat_id=100, now=1_030)

    assert result == {"status": "cooldown", "remaining": 30}


async def test_try_start_allows_run_after_cooldown(clean_db):
    first = await try_start_convene(clean_db, chat_id=100, now=1_000)
    assert await finalize_convene(clean_db, 100, first["run_id"]) == "finalized"

    second = await try_start_convene(clean_db, chat_id=100, now=1_060)

    assert second["status"] == "started"
    assert second["run_id"] != first["run_id"]


async def test_concurrent_starts_only_one_wins(clean_db):
    results = await asyncio.gather(
        try_start_convene(clean_db, chat_id=100, now=1_000, run_id="run-a"),
        try_start_convene(clean_db, chat_id=100, now=1_000, run_id="run-b"),
    )

    statuses = sorted(result["status"] for result in results)
    assert statuses == ["already_active", "started"]
    state = await get_convene_state(clean_db, 100)
    assert state["run_id"] in {"run-a", "run-b"}


async def test_stop_active_and_repeat_stop(clean_db):
    await try_start_convene(clean_db, chat_id=100, now=1_000)

    assert await stop_convene(clean_db, 100) == "stopped"
    assert await stop_convene(clean_db, 100) == "already_stopped"
    state = await get_convene_state(clean_db, 100)
    assert state["active"] is True
    assert state["stopped"] is True


async def test_stop_inactive(clean_db):
    assert await stop_convene(clean_db, 100) == "inactive"


async def test_finalize_requires_current_run_and_preserves_stop(clean_db):
    result = await try_start_convene(clean_db, chat_id=100, now=1_000)
    assert await finalize_convene(clean_db, 100, "stale-run") == "ignored"
    assert await stop_convene(clean_db, 100) == "stopped"
    assert await finalize_convene(clean_db, 100, result["run_id"]) == "finalized"
    assert await finalize_convene(clean_db, 100, result["run_id"]) == "ignored"

    state = await get_convene_state(clean_db, 100)
    assert state["active"] is False
    assert state["stopped"] is True


async def test_start_rolls_back_state_and_cooldown_on_sql_error(clean_db):
    await try_start_convene(clean_db, chat_id=100, now=1_000)
    current_run = (await get_convene_state(clean_db, 100))["run_id"]
    await finalize_convene(clean_db, 100, current_run)

    await clean_db.execute(
        """
        CREATE OR REPLACE FUNCTION convene_start_failure()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'forced convene state failure';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    await clean_db.execute(
        """
        CREATE TRIGGER convene_start_failure_trigger
        BEFORE UPDATE ON convene_state
        FOR EACH ROW EXECUTE FUNCTION convene_start_failure();
        """
    )
    try:
        with pytest.raises(asyncpg.PostgresError):
            await try_start_convene(clean_db, chat_id=100, now=1_100)
    finally:
        await clean_db.execute(
            "DROP TRIGGER IF EXISTS convene_start_failure_trigger ON convene_state"
        )
        await clean_db.execute("DROP FUNCTION IF EXISTS convene_start_failure()")

    state = await get_convene_state(clean_db, 100)
    assert state["active"] is False
    assert await get_convene_cooldown(clean_db, 100) == 1_000
