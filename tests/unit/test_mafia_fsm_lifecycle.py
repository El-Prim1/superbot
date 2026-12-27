import asyncio

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from infrastructure.mafia.fsm_activity import (
    MAFIA_FSM_TTL_SECONDS,
    MafiaFsmCleanupWorker,
    MafiaSessionActivityRegistry,
)
from infrastructure.mafia.lifecycle import MafiaFsmLifecycle, MafiaFsmStorage


class GatedClearStorage(MemoryStorage):
    def __init__(self, key: StorageKey) -> None:
        super().__init__()
        self.key = key
        self.clear_started = asyncio.Event()
        self.allow_clear = asyncio.Event()
        self.closed = False
        self.state_at_close: str | None = None

    async def set_data(self, key: StorageKey, data: dict) -> None:
        if key == self.key and not data and not self.allow_clear.is_set():
            self.clear_started.set()
            await self.allow_clear.wait()
        await super().set_data(key, data)

    async def close(self) -> None:
        self.state_at_close = await self.get_state(self.key)
        self.closed = True


class StopObservedWorker(MafiaFsmCleanupWorker):
    def __init__(self, *args, **kwargs) -> None:
        self.stop_started = asyncio.Event()
        super().__init__(*args, **kwargs)

    async def stop(self) -> None:
        self.stop_started.set()
        await super().stop()


class FirstTickSleep:
    def __init__(self) -> None:
        self.calls = 0
        self.later_sleep = asyncio.Event()

    async def __call__(self, delay: float) -> None:
        self.calls += 1
        if self.calls == 1:
            return
        await self.later_sleep.wait()


@pytest.mark.asyncio
async def test_storage_closes_only_after_active_cleanup_finishes():
    key = StorageKey(bot_id=1, chat_id=41, user_id=41)
    raw_storage = GatedClearStorage(key)
    lifecycle = MafiaFsmLifecycle()
    storage = MafiaFsmStorage(raw_storage, lifecycle)
    context = FSMContext(storage, key)
    await context.set_state("RevealState:waiting_for_number_or_forward")
    await context.set_data({"table_players": {1: "Alice"}})

    registry = MafiaSessionActivityRegistry(clock=lambda: 100_000)
    registry.touch(key, at=100_000 - MAFIA_FSM_TTL_SECONDS - 1)
    worker = StopObservedWorker(
        storage,
        registry,
        clock=lambda: 100_000,
        sleep=FirstTickSleep(),
        lifecycle=lifecycle,
    )
    worker.start()
    await raw_storage.clear_started.wait()

    close_task = asyncio.create_task(storage.close())
    await worker.stop_started.wait()
    assert not raw_storage.closed
    assert not close_task.done()

    raw_storage.allow_clear.set()
    await close_task

    assert raw_storage.closed
    assert raw_storage.state_at_close is None
    assert not worker.is_running
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_lifecycle_waits_for_every_callback_and_surfaces_failures():
    lifecycle = MafiaFsmLifecycle()
    failed_callback_started = asyncio.Event()
    successful_callback_started = asyncio.Event()
    finish_successful_callback = asyncio.Event()

    async def failed_callback() -> None:
        failed_callback_started.set()
        raise RuntimeError("controlled shutdown failure")

    async def successful_callback() -> None:
        successful_callback_started.set()
        await finish_successful_callback.wait()

    lifecycle.register_shutdown_callback(failed_callback)
    lifecycle.register_shutdown_callback(successful_callback)
    shutdown_task = asyncio.create_task(lifecycle.shutdown())
    await failed_callback_started.wait()
    await successful_callback_started.wait()

    assert not shutdown_task.done()
    finish_successful_callback.set()
    with pytest.raises(ExceptionGroup) as error:
        await shutdown_task
    assert str(error.value.exceptions[0]) == "controlled shutdown failure"


@pytest.mark.asyncio
async def test_cancelling_shutdown_caller_still_awaits_background_cleanup():
    lifecycle = MafiaFsmLifecycle()
    callback_started = asyncio.Event()
    finish_callback = asyncio.Event()
    callback_finished = asyncio.Event()

    async def callback() -> None:
        callback_started.set()
        await finish_callback.wait()
        callback_finished.set()

    lifecycle.register_shutdown_callback(callback)
    shutdown_task = asyncio.create_task(lifecycle.shutdown())
    await callback_started.wait()
    shutdown_task.cancel()

    assert not callback_finished.is_set()
    finish_callback.set()
    with pytest.raises(asyncio.CancelledError):
        await shutdown_task
    assert callback_finished.is_set()
