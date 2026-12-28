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


class GatedStorage(MemoryStorage):
    def __init__(self) -> None:
        super().__init__()
        self.close_started = asyncio.Event()
        self.close_release = asyncio.Event()
        self.close_calls = 0
        self.closed = False
        self.state_at_close: str | None = None

    async def close(self) -> None:
        self.close_calls += 1
        self.close_started.set()
        await self.close_release.wait()
        self.state_at_close = await self.get_state(
            StorageKey(bot_id=1, chat_id=1, user_id=1)
        )
        self.closed = True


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


@pytest.mark.asyncio
async def test_tracked_task_is_cancelled_and_completed_by_shutdown():
    lifecycle = MafiaFsmLifecycle()
    started = asyncio.Event()
    finished = asyncio.Event()

    async def background() -> None:
        started.set()
        try:
            await asyncio.sleep(3600)
        finally:
            finished.set()

    task = asyncio.create_task(background(), name="tracked-background")
    lifecycle.track_task(task)
    await started.wait()

    await lifecycle.shutdown()

    assert task.done()
    assert task.cancelled()
    assert finished.is_set()


@pytest.mark.asyncio
async def test_shutdown_waits_for_tracked_task_before_raw_storage_close():
    raw_storage = GatedStorage()
    lifecycle = MafiaFsmLifecycle()
    storage = MafiaFsmStorage(raw_storage, lifecycle)
    started = asyncio.Event()
    finished = asyncio.Event()

    async def background() -> None:
        started.set()
        try:
            await asyncio.sleep(3600)
        finally:
            finished.set()

    task = asyncio.create_task(background())
    lifecycle.track_task(task)
    await started.wait()

    close_task = asyncio.create_task(storage.close())
    await raw_storage.close_started.wait()
    await asyncio.sleep(0)

    assert not close_task.done()
    assert task.done()
    assert task.cancelled()
    assert finished.is_set()
    assert not raw_storage.closed

    raw_storage.close_release.set()
    await close_task

    assert raw_storage.close_calls == 1
    assert raw_storage.closed


@pytest.mark.asyncio
async def test_task_registration_after_shutdown_started_is_rejected():
    lifecycle = MafiaFsmLifecycle()
    started = asyncio.Event()
    release_callback = asyncio.Event()

    async def slow_callback() -> None:
        started.set()
        await release_callback.wait()

    lifecycle.register_shutdown_callback(slow_callback)
    shutdown_task = asyncio.create_task(lifecycle.shutdown())
    await started.wait()

    leaked: list[asyncio.Task] = []
    for _ in range(50):
        task = asyncio.create_task(asyncio.sleep(3600), name="late-task")
        with pytest.raises(RuntimeError, match="shutdown has already started"):
            lifecycle.track_task(task)
        leaked.append(task)

    for task in leaked:
        task.cancel()
    release_callback.set()
    await shutdown_task


@pytest.mark.asyncio
async def test_registration_while_shutdown_not_started_then_shutdown_awaits_task():
    lifecycle = MafiaFsmLifecycle()
    release = asyncio.Event()
    started = asyncio.Event()

    async def background() -> None:
        started.set()
        await release.wait()

    task = asyncio.create_task(background(), name="racy-task")
    await started.wait()

    async def register_then_shutdown() -> None:
        for _ in range(1000):
            try:
                lifecycle.track_task(task)
                break
            except RuntimeError:
                await asyncio.sleep(0)
        await lifecycle.shutdown()

    await asyncio.create_task(register_then_shutdown())
    release.set()
    await lifecycle.shutdown()

    assert task.done()


@pytest.mark.asyncio
async def test_repeated_successful_shutdown_does_not_run_callbacks_again():
    lifecycle = MafiaFsmLifecycle()
    calls = 0

    async def callback() -> None:
        nonlocal calls
        calls += 1

    lifecycle.register_shutdown_callback(callback)
    await lifecycle.shutdown()
    await lifecycle.shutdown()

    assert calls == 1


@pytest.mark.asyncio
async def test_shutdown_failure_is_surfaced_and_close_can_be_retried():
    raw_storage = GatedStorage()
    lifecycle = MafiaFsmLifecycle()
    storage = MafiaFsmStorage(raw_storage, lifecycle)
    release_callback = asyncio.Event()
    ok_callback_calls = 0
    fail = {"active": True}

    async def failing_callback() -> None:
        await release_callback.wait()
        if fail["active"]:
            raise RuntimeError("controlled callback failure")

    lifecycle.register_shutdown_callback(failing_callback)

    close_task = asyncio.create_task(storage.close())
    await asyncio.sleep(0)
    raw_storage.close_release.set()
    release_callback.set()

    with pytest.raises(ExceptionGroup) as error:
        await close_task
    assert str(error.value.exceptions[0]) == "controlled callback failure"

    assert raw_storage.close_calls == 1
    assert raw_storage.closed

    fail["active"] = False

    async def ok_callback() -> None:
        nonlocal ok_callback_calls
        ok_callback_calls += 1

    lifecycle.register_shutdown_callback(ok_callback)
    await storage.close()

    assert ok_callback_calls == 1
    assert raw_storage.close_calls == 1

    await storage.close()
    assert raw_storage.close_calls == 1
    assert ok_callback_calls == 1


@pytest.mark.asyncio
async def test_active_advocate_dispatch_is_not_cancelled_with_debounce_task():
    from handlers.mafia.advocate import _INTERNAL_DEBOUNCE_CALLBACK

    lifecycle = MafiaFsmLifecycle()
    raw_storage = GatedStorage()
    storage = MafiaFsmStorage(raw_storage, lifecycle)
    dispatcher_calls: list[str] = []
    release_dispatch = asyncio.Event()
    observer_started = asyncio.Event()
    debounce_cancelled = asyncio.Event()

    async def feed_update(bot, update, **kwargs):
        dispatcher_calls.append(kwargs["data"])
        observer_started.set()
        await release_dispatch.wait()

    dispatcher = type(
        "DispatcherStub",
        (),
        {"feed_update": staticmethod(feed_update)},
    )()

    async def run_debounce_task() -> None:
        dispatch_task = asyncio.create_task(
            dispatcher.feed_update(None, None, data=_INTERNAL_DEBOUNCE_CALLBACK)
        )
        try:
            await asyncio.shield(dispatch_task)
        except asyncio.CancelledError:
            debounce_cancelled.set()
            await asyncio.shield(dispatch_task)

    debounce_task = asyncio.create_task(run_debounce_task())
    await observer_started.wait()
    lifecycle.track_task(debounce_task)

    close_task = asyncio.create_task(storage.close())
    await debounce_cancelled.wait()
    assert not close_task.done()

    release_dispatch.set()
    raw_storage.close_release.set()
    await close_task

    assert dispatcher_calls == [_INTERNAL_DEBOUNCE_CALLBACK]
    assert raw_storage.close_calls == 1