import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import pytest
from aiogram import types
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import DeleteMessage

from handlers.mafia.middleware import MafiaFsmMiddleware
from handlers.mafia.ui.texts import AUTO_DELETE_EXEMPT_REPLY_TEXTS
from infrastructure.mafia.fsm_activity import (
    MAFIA_FSM_CLEANUP_INTERVAL_SECONDS,
    MAFIA_FSM_TTL_SECONDS,
    MafiaFsmCleanupWorker,
    MafiaSessionActivityRegistry,
    is_mafia_fsm_state,
)


@pytest.fixture(scope="module")
def contract() -> dict:
    path = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "mafia_behavior_contract.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))


class FakeClock:
    def __init__(self, now: float = 1_000_000) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class GatedMemoryStorage(MemoryStorage):
    def __init__(self) -> None:
        super().__init__()
        self.gate_next_read = False
        self.read_started = asyncio.Event()
        self.allow_read = asyncio.Event()

    async def get_state(self, key: StorageKey) -> str | None:
        if self.gate_next_read:
            self.gate_next_read = False
            self.read_started.set()
            await self.allow_read.wait()
        return await super().get_state(key)


class GatedClearMemoryStorage(MemoryStorage):
    def __init__(self) -> None:
        super().__init__()
        self.gate_clear_state = False
        self.gate_clear_data = False
        self.clear_started = asyncio.Event()
        self.allow_clear = asyncio.Event()

    async def set_state(
        self,
        key: StorageKey,
        state: str | None = None,
    ) -> None:
        if state is None and self.gate_clear_state:
            self.gate_clear_state = False
            self.clear_started.set()
            await self.allow_clear.wait()
        await super().set_state(key, state)

    async def set_data(self, key: StorageKey, data: dict) -> None:
        if not data and self.gate_clear_data:
            self.gate_clear_data = False
            self.clear_started.set()
            await self.allow_clear.wait()
        await super().set_data(key, data)


class ObservedRegistry(MafiaSessionActivityRegistry):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.event_started = asyncio.Event()
        self.lock_requested = asyncio.Event()
        self.removed_keys: list[StorageKey] = []

    def begin_event(self, key: StorageKey) -> None:
        super().begin_event(key)
        self.event_started.set()

    def remove(
        self,
        key: StorageKey,
        *,
        session_id: str | None = None,
    ) -> bool:
        self.removed_keys.append(key)
        return super().remove(key, session_id=session_id)

    @asynccontextmanager
    async def session_lock(self, key: StorageKey):
        self.lock_requested.set()
        async with super().session_lock(key):
            yield


def make_key(user_id: int) -> StorageKey:
    return StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)


def make_message(text: str) -> types.Message:
    return types.Message(
        message_id=5,
        date=datetime.now(timezone.utc),
        chat=types.Chat(id=5, type="private"),
        text=text,
    )


async def set_fsm(
    storage: MemoryStorage,
    key: StorageKey,
    state: str | None,
    *,
    data: dict | None = None,
) -> FSMContext:
    context = FSMContext(storage, key)
    await context.set_state(state)
    if data is not None:
        await context.set_data(data)
    return context


async def passthrough_handler(event, data):
    return "handled"


def test_registry_tracks_activity_and_pending_events_per_session():
    clock = FakeClock()
    registry = MafiaSessionActivityRegistry(clock=clock)
    first = make_key(10)
    second = make_key(20)

    registry.touch(first)
    first_session_id = registry.session_id(first)
    clock.now += 10
    registry.touch(first)
    registry.touch(second)

    assert registry.last_activity(first) == clock.now
    assert registry.last_activity(second) == clock.now
    assert registry.session_id(first) == first_session_id
    assert first_session_id != registry.session_id(second)
    assert len(registry.snapshot()) == 2

    registry.begin_event(first)
    registry.begin_event(first)
    assert registry.has_in_flight_event(first)
    assert not registry.has_in_flight_event(second)
    registry.end_event(first)
    assert registry.has_in_flight_event(first)
    registry.end_event(first)
    assert not registry.has_in_flight_event(first)

    registry.remove(first)
    assert registry.last_activity(first) is None
    assert registry.last_activity(second) == clock.now


def test_registry_does_not_remove_a_newer_session_generation():
    clock = FakeClock()
    registry = MafiaSessionActivityRegistry(clock=clock)
    key = make_key(28)
    registry.touch(key)
    old_session_id = registry.session_id(key)

    registry.remove(key)
    clock.now += 1
    registry.touch(key)
    new_session_id = registry.session_id(key)

    assert new_session_id != old_session_id
    assert not registry.remove(key, session_id=old_session_id)
    assert registry.session_id(key) == new_session_id
    assert registry.last_activity(key) == clock.now


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("RevealState:waiting_for_number_or_forward", True),
        ("CreateList:waiting_for_dump", True),
        ("AdvocateState:waiting_for_list", True),
        ("ZovBotState:waiting_for_message", False),
        ("RevealState", False),
        (None, False),
    ],
)
def test_mafia_state_detection(state, expected):
    assert is_mafia_fsm_state(state) is expected


@pytest.mark.asyncio
async def test_middleware_tracks_and_deletes_message_for_active_mafia_state(monkeypatch):
    storage = MemoryStorage()
    key = make_key(10)
    state = await set_fsm(storage, key, "RevealState:waiting_for_number_or_forward")
    registry = MafiaSessionActivityRegistry()
    middleware = MafiaFsmMiddleware(registry)
    message = make_message("incoming")
    deleted = []
    handled = []

    async def delete(self, **kwargs):
        deleted.append(self.message_id)
        return DeleteMessage(chat_id=self.chat.id, message_id=self.message_id)

    async def handler(event, data):
        handled.append(event)
        return "handled"

    monkeypatch.setattr(types.Message, "delete", delete)
    result = await middleware(handler, message, {"state": state})

    assert result == "handled"
    assert deleted == [message.message_id]
    assert handled == [message]
    assert registry.last_activity(key) is not None
    assert not registry.has_in_flight_event(key)


@pytest.mark.asyncio
async def test_middleware_does_not_track_or_delete_non_mafia_state(monkeypatch):
    storage = MemoryStorage()
    key = make_key(11)
    state = await set_fsm(storage, key, "ZovBotState:waiting_for_message")
    registry = MafiaSessionActivityRegistry()
    middleware = MafiaFsmMiddleware(registry)
    deleted = []

    async def delete(self, **kwargs):
        deleted.append(self.message_id)

    monkeypatch.setattr(types.Message, "delete", delete)
    result = await middleware(
        passthrough_handler,
        make_message("incoming"),
        {"state": state},
    )

    assert result == "handled"
    assert deleted == []
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_middleware_tracks_mafia_session_started_by_handler():
    storage = MemoryStorage()
    key = make_key(15)
    state = await set_fsm(storage, key, None)
    registry = MafiaSessionActivityRegistry()
    middleware = MafiaFsmMiddleware(registry)

    async def start_session(event, data):
        await state.set_state("AdvocateState:waiting_for_list")

    assert registry.last_activity(key) is None
    await middleware(
        start_session,
        types.TelegramObject(),
        {"state": state},
    )

    assert registry.last_activity(key) is not None


@pytest.mark.asyncio
async def test_middleware_preserves_contract_message_exemptions(monkeypatch):
    storage = MemoryStorage()
    key = make_key(12)
    state = await set_fsm(storage, key, "AdvocateState:waiting_for_list")
    registry = MafiaSessionActivityRegistry()
    middleware = MafiaFsmMiddleware(registry)
    deleted = []

    async def delete(self, **kwargs):
        deleted.append(self.message_id)

    monkeypatch.setattr(types.Message, "delete", delete)
    for exempt_text in AUTO_DELETE_EXEMPT_REPLY_TEXTS:
        await middleware(
            passthrough_handler,
            make_message(exempt_text),
            {"state": state},
        )

    assert deleted == []
    assert registry.last_activity(key) is not None


@pytest.mark.parametrize(
    "error_type",
    [TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError],
)
@pytest.mark.asyncio
async def test_telegram_delete_errors_do_not_interrupt_handler(
    error_type,
    monkeypatch,
):
    storage = MemoryStorage()
    key = make_key(13)
    state = await set_fsm(storage, key, "RevealState:waiting_for_number_or_forward")
    registry = MafiaSessionActivityRegistry()
    middleware = MafiaFsmMiddleware(registry)
    message = make_message("incoming")
    error = error_type(
        method=DeleteMessage(chat_id=key.chat_id, message_id=message.message_id),
        message="Telegram deletion failed",
    )
    handled = []

    async def delete(self, **kwargs):
        raise error

    async def handler(event, data):
        handled.append(event)
        return "handled"

    monkeypatch.setattr(types.Message, "delete", delete)
    result = await middleware(handler, message, {"state": state})

    assert result == "handled"
    assert handled == [message]


@pytest.mark.asyncio
async def test_middleware_does_not_suppress_unexpected_delete_errors(monkeypatch):
    storage = MemoryStorage()
    key = make_key(14)
    state = await set_fsm(storage, key, "RevealState:waiting_for_number_or_forward")
    registry = MafiaSessionActivityRegistry()
    middleware = MafiaFsmMiddleware(registry)
    handled = []

    async def delete(self, **kwargs):
        raise RuntimeError("unexpected middleware failure")

    async def handler(event, data):
        handled.append(event)

    monkeypatch.setattr(types.Message, "delete", delete)
    with pytest.raises(RuntimeError, match="unexpected middleware failure"):
        await middleware(handler, make_message("incoming"), {"state": state})

    assert handled == []
    assert not registry.has_in_flight_event(key)


@pytest.mark.asyncio
async def test_cleanup_observes_ttl_boundary_then_clears_expired_mafia_state():
    clock = FakeClock()
    storage = MemoryStorage()
    key = make_key(20)
    context = await set_fsm(
        storage,
        key,
        "CreateList:waiting_for_dump",
        data={"players": ["Alice"]},
    )
    registry = MafiaSessionActivityRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)

    assert await worker.cleanup_once() == 0
    assert await context.get_state() == "CreateList:waiting_for_dump"

    clock.now += 1
    assert await worker.cleanup_once() == 1
    assert await context.get_state() is None
    assert await context.get_data() == {}
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_cleanup_drops_missing_state_registry_entry_without_touching_other_data():
    clock = FakeClock()
    storage = MemoryStorage()
    key = make_key(21)
    context = await set_fsm(storage, key, None, data={"preserve": "user data"})
    registry = MafiaSessionActivityRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)

    assert await worker.cleanup_once() == 1
    assert await context.get_state() is None
    assert await context.get_data() == {"preserve": "user data"}
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_cleanup_drops_non_mafia_state_without_clearing_it():
    clock = FakeClock()
    storage = MemoryStorage()
    key = make_key(22)
    context = await set_fsm(
        storage,
        key,
        "ZovBotState:waiting_for_message",
        data={"preserve": "global data"},
    )
    registry = MafiaSessionActivityRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)

    assert await worker.cleanup_once() == 1
    assert await context.get_state() == "ZovBotState:waiting_for_message"
    assert await context.get_data() == {"preserve": "global data"}
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_activity_during_cleanup_check_protects_new_mafia_session():
    clock = FakeClock()
    storage = GatedMemoryStorage()
    key = make_key(23)
    context = await set_fsm(
        storage,
        key,
        "RevealState:waiting_for_number_or_forward",
        data={"old": "data"},
    )
    registry = ObservedRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)
    middleware = MafiaFsmMiddleware(registry, clock=clock)
    storage.gate_next_read = True

    cleanup_task = asyncio.create_task(worker.cleanup_once())
    await storage.read_started.wait()

    async def start_new_session(event, data):
        await context.set_state("AdvocateState:waiting_for_list")
        await context.set_data({"new": "session"})

    middleware_task = asyncio.create_task(
        middleware(
            start_new_session,
            types.TelegramObject(),
            {"state": context},
        )
    )
    await registry.event_started.wait()
    assert registry.has_in_flight_event(key)

    storage.allow_read.set()
    assert await cleanup_task == 0
    await middleware_task

    assert await context.get_state() == "AdvocateState:waiting_for_list"
    assert await context.get_data() == {"new": "session"}
    assert registry.last_activity(key) == clock.now


@pytest.mark.parametrize("clear_stage", ["state", "data"])
@pytest.mark.asyncio
async def test_event_during_context_clear_restores_session_and_activity(clear_stage):
    clock = FakeClock()
    storage = GatedClearMemoryStorage()
    key = make_key(29)
    context = await set_fsm(
        storage,
        key,
        "RevealState:waiting_for_number_or_forward",
        data={"players": ["Alice"], "main_message_id": 17},
    )
    registry = ObservedRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)
    middleware = MafiaFsmMiddleware(registry, clock=clock)
    if clear_stage == "state":
        storage.gate_clear_state = True
    else:
        storage.gate_clear_data = True

    cleanup_task = asyncio.create_task(worker.cleanup_once())
    await storage.clear_started.wait()

    async def start_new_session(event, data):
        await context.set_state("AdvocateState:active_session")
        await context.set_data({"players": ["Bob"], "all_excluded": ["Alice"]})

    middleware_task = asyncio.create_task(
        middleware(
            start_new_session,
            types.TelegramObject(),
            {"state": context},
        )
    )
    await registry.event_started.wait()
    assert registry.has_in_flight_event(key)

    storage.allow_clear.set()
    assert await cleanup_task == 0
    await middleware_task

    assert await context.get_state() == "AdvocateState:active_session"
    assert await context.get_data() == {
        "players": ["Bob"],
        "all_excluded": ["Alice"],
    }
    assert registry.last_activity(key) == clock.now
    assert registry.has_in_flight_event(key) is False
    assert registry.removed_keys == []


@pytest.mark.asyncio
async def test_cleanup_and_handler_clear_are_serialized_per_session():
    clock = FakeClock()
    storage = MemoryStorage()
    key = make_key(24)
    context = await set_fsm(
        storage,
        key,
        "RevealState:waiting_for_number_or_forward",
        data={"preserve": "handler-owned"},
    )
    registry = ObservedRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)
    middleware = MafiaFsmMiddleware(registry, clock=clock)
    handler_started = asyncio.Event()
    finish_handler = asyncio.Event()

    async def clear_in_handler(event, data):
        handler_started.set()
        await finish_handler.wait()
        await context.clear()

    middleware_task = asyncio.create_task(
        middleware(
            clear_in_handler,
            types.TelegramObject(),
            {"state": context},
        )
    )
    await handler_started.wait()
    registry.lock_requested.clear()
    cleanup_task = asyncio.create_task(worker.cleanup_once())
    await registry.lock_requested.wait()
    finish_handler.set()

    await middleware_task
    assert await cleanup_task == 0
    assert await context.get_state() is None
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_concurrent_cleanup_attempts_remove_session_only_once():
    clock = FakeClock()
    storage = GatedMemoryStorage()
    key = make_key(25)
    context = await set_fsm(storage, key, "AdvocateState:waiting_for_list")
    registry = ObservedRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)
    storage.gate_next_read = True

    first = asyncio.create_task(worker.cleanup_once())
    await storage.read_started.wait()
    registry.lock_requested.clear()
    second = asyncio.create_task(worker.cleanup_once())
    await registry.lock_requested.wait()
    storage.allow_read.set()

    assert sum(await asyncio.gather(first, second)) == 1
    assert await context.get_state() is None
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_cleanup_error_isolated_to_failed_session(caplog):
    class FailingMemoryStorage(MemoryStorage):
        async def get_state(self, key: StorageKey) -> str | None:
            if key == failed_key:
                raise RuntimeError("controlled storage failure")
            return await super().get_state(key)

    clock = FakeClock()
    failed_key = make_key(26)
    healthy_key = make_key(27)
    storage = FailingMemoryStorage()
    healthy_context = await set_fsm(
        storage,
        healthy_key,
        "RevealState:waiting_for_number_or_forward",
    )
    registry = MafiaSessionActivityRegistry(clock=clock)
    registry.touch(failed_key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    registry.touch(healthy_key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)

    assert await worker.cleanup_once() == 1
    assert registry.last_activity(failed_key) is not None
    assert await healthy_context.get_state() is None
    assert "Mafia FSM cleanup failed for session_id=" in caplog.text
    failure_record = next(
        record
        for record in caplog.records
        if "Mafia FSM cleanup failed" in record.getMessage()
    )
    assert str(failed_key) not in failure_record.getMessage()


@pytest.mark.asyncio
async def test_failed_clear_restores_session_and_cleanup_continues(caplog):
    class FailingClearStorage(MemoryStorage):
        async def set_data(self, key: StorageKey, data: dict) -> None:
            if key == failed_key and not data:
                raise RuntimeError("controlled clear failure")
            await super().set_data(key, data)

    clock = FakeClock()
    failed_key = make_key(30)
    healthy_key = make_key(31)
    storage = FailingClearStorage()
    failed_context = await set_fsm(
        storage,
        failed_key,
        "RevealState:waiting_for_number_or_forward",
        data={"table_players": {1: "Alice"}},
    )
    healthy_context = await set_fsm(
        storage,
        healthy_key,
        "CreateList:table_dump_ready",
        data={"table_players": {1: "Bob"}},
    )
    registry = MafiaSessionActivityRegistry(clock=clock)
    registry.touch(failed_key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    registry.touch(healthy_key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)
    worker = MafiaFsmCleanupWorker(storage, registry, clock=clock)

    assert await worker.cleanup_once() == 1

    assert await failed_context.get_state() == (
        "RevealState:waiting_for_number_or_forward"
    )
    assert await failed_context.get_data() == {"table_players": {1: "Alice"}}
    assert registry.last_activity(failed_key) is not None
    assert await healthy_context.get_state() is None
    assert await healthy_context.get_data() == {}
    assert registry.last_activity(healthy_key) is None
    assert "controlled clear failure" in caplog.text


@pytest.mark.asyncio
async def test_worker_cancellation_waits_for_active_cleanup_to_finish():
    clock = FakeClock()
    key = make_key(32)
    storage = GatedClearMemoryStorage()
    context = await set_fsm(
        storage,
        key,
        "AdvocateState:active_session",
        data={"players": ["Alice"]},
    )
    storage.gate_clear_data = True
    registry = MafiaSessionActivityRegistry(clock=clock)
    registry.touch(key, at=clock.now - MAFIA_FSM_TTL_SECONDS - 1)

    async def immediate_sleep(delay: float) -> None:
        return None

    worker = MafiaFsmCleanupWorker(
        storage,
        registry,
        clock=clock,
        sleep=immediate_sleep,
    )
    run_task = asyncio.create_task(worker.run())
    await storage.clear_started.wait()
    run_task.cancel()
    storage.allow_clear.set()

    with pytest.raises(asyncio.CancelledError):
        await run_task

    assert await context.get_state() is None
    assert await context.get_data() == {}
    assert registry.last_activity(key) is None


@pytest.mark.asyncio
async def test_cleanup_worker_uses_contract_interval_and_stops_cleanly():
    sleep_started = asyncio.Event()
    never_release = asyncio.Event()
    delays = []

    async def controlled_sleep(delay: float) -> None:
        delays.append(delay)
        sleep_started.set()
        await never_release.wait()

    worker = MafiaFsmCleanupWorker(
        MemoryStorage(),
        MafiaSessionActivityRegistry(),
        sleep=controlled_sleep,
    )

    worker.start()
    await sleep_started.wait()
    assert worker.is_running
    assert delays == [MAFIA_FSM_CLEANUP_INTERVAL_SECONDS]
    assert MAFIA_FSM_CLEANUP_INTERVAL_SECONDS == 60
    await worker.stop()
    assert not worker.is_running


def test_cleanup_ttl_and_interval_match_contract(contract):
    ttl_contract = contract["ui_fsm"]["ttl"]
    auto_delete_contract = contract["ui_fsm"]["auto_delete"]

    assert MAFIA_FSM_TTL_SECONDS == ttl_contract["seconds"] == 24 * 60 * 60
    assert (
        MAFIA_FSM_CLEANUP_INTERVAL_SECONDS
        == ttl_contract["cleanup_interval_seconds"]
        == 60
    )
    assert list(AUTO_DELETE_EXEMPT_REPLY_TEXTS) == (
        auto_delete_contract["exempt_reply_texts"]
    )
