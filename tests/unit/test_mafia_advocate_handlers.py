import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from aiogram import Bot, Dispatcher, Router, types
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import BaseStorage, StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.strategy import FSMStrategy
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageText,
    SendMessage,
)

from domain.mafia.advocate import build_advocate_summary
from handlers.mafia.advocate import (
    _FsmAdvocateResponsePort,
    _FsmAdvocateSessionPort,
    _internal_debounce_update,
    _session_key,
    _storage_key,
)
from handlers.mafia.advocate_states import AdvocateState
from handlers.mafia.middleware import MafiaFsmMiddleware
from handlers.mafia.router import create_mafia_root_router
from handlers.mafia.screens import MAIN_MESSAGE_ID_KEY
from handlers.mafia.ui.navigation import BACK_TEXT, HOME_CALLBACK, HOME_TEXT
from handlers.module_routing import ModuleRoutingSnapshotMiddleware
from handlers.system import create_system_router
from handlers.routing_context import ADVOCATE_INTERNAL_MARKER_KEY
from infrastructure.mafia.fsm_activity import MafiaSessionActivityRegistry
from infrastructure.mafia.lifecycle import MafiaFsmLifecycle, MafiaFsmStorage
from services.mafia.advocate import BATCH_DEBOUNCE_DELAY
from services.mafia.ports import AdvocateSession
from services.module_preferences.service import UserModulePreferenceService


class RecordingTelegramSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[Any] = []
        self.messages: dict[tuple[int, int], types.Message] = {}
        self.sent_messages: list[types.Message] = []
        self.next_message_id = 100
        self.failures: list[tuple[type, type[Exception], str]] = []
        self.block_delete = False
        self.delete_entered = asyncio.Event()
        self.delete_release = asyncio.Event()
        self.block_edit = False
        self.edit_entered = asyncio.Event()
        self.edit_release = asyncio.Event()

    async def close(self) -> None:
        return None

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        if False:
            yield b""

    async def make_request(self, bot: Bot, method, timeout: int | None = None):
        self.calls.append(method)
        for index, (method_type, error_type, message) in enumerate(self.failures):
            if isinstance(method, method_type):
                del self.failures[index]
                raise error_type(method, message)

        if isinstance(method, DeleteMessage):
            if self.block_delete:
                self.block_delete = False
                self.delete_entered.set()
                await self.delete_release.wait()
            return True
        if isinstance(method, SendMessage):
            message = self._make_message(
                bot,
                method.chat_id,
                self.next_message_id,
                text=method.text,
                reply_markup=method.reply_markup,
            )
            self.next_message_id += 1
            self.messages[(message.chat.id, message.message_id)] = message
            self.sent_messages.append(message)
            return message
        if isinstance(method, EditMessageText):
            if self.block_edit:
                self.block_edit = False
                self.edit_entered.set()
                await self.edit_release.wait()
            message = self._make_message(
                bot,
                method.chat_id,
                method.message_id,
                text=method.text,
                reply_markup=method.reply_markup,
            )
            self.messages[(message.chat.id, message.message_id)] = message
            return message
        if isinstance(method, AnswerCallbackQuery):
            return True
        raise AssertionError(f"Unexpected Telegram method: {type(method).__name__}")

    def seed_message(
        self,
        bot: Bot,
        chat_id: int,
        message_id: int,
        text: str,
    ) -> types.Message:
        message = self._make_message(bot, chat_id, message_id, text=text)
        self.messages[(chat_id, message_id)] = message
        return message

    @staticmethod
    def _make_message(
        bot: Bot,
        chat_id: int | str | None,
        message_id: int | None,
        *,
        text: str | None = None,
        reply_markup: types.InlineKeyboardMarkup | None = None,
    ) -> types.Message:
        assert chat_id is not None and message_id is not None
        numeric_chat_id = int(chat_id)
        return types.Message(
            message_id=message_id,
            date=datetime.now(timezone.utc),
            chat=types.Chat(
                id=numeric_chat_id,
                type="private" if numeric_chat_id > 0 else "supergroup",
            ),
            from_user=types.User(
                id=bot.id,
                is_bot=True,
                first_name="Test bot",
            ),
            text=text,
            reply_markup=reply_markup,
        ).as_(bot)


class ControlledSleep:
    def __init__(self) -> None:
        self.delays: list[float] = []
        self._releases: list[asyncio.Future[None]] = []
        self._call_waiters: dict[int, asyncio.Event] = {}

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        future = asyncio.get_running_loop().create_future()
        self._releases.append(future)
        for count, event in tuple(self._call_waiters.items()):
            if len(self.delays) >= count:
                event.set()
                del self._call_waiters[count]
        await future

    async def wait_for_calls(self, count: int) -> None:
        if len(self.delays) >= count:
            return
        event = self._call_waiters.setdefault(count, asyncio.Event())
        await event.wait()

    def release(self, index: int) -> None:
        future = self._releases[index]
        if not future.done():
            future.set_result(None)


class TaskTrackingRegistry(MafiaSessionActivityRegistry):
    def __init__(self) -> None:
        super().__init__()
        self.lock_owners: dict[StorageKey, asyncio.Task | None] = {}
        self.events_started = 0
        self.events_completed = 0
        self._start_waiters: dict[int, asyncio.Event] = {}
        self._completion_waiters: dict[int, asyncio.Event] = {}

    def begin_event(self, key: StorageKey) -> None:
        super().begin_event(key)
        self.events_started += 1
        self._signal_waiters(self._start_waiters, self.events_started)

    def end_event(self, key: StorageKey) -> None:
        super().end_event(key)
        self.events_completed += 1
        self._signal_waiters(self._completion_waiters, self.events_completed)

    @asynccontextmanager
    async def session_lock(self, key: StorageKey):
        async with super().session_lock(key):
            self.lock_owners[key] = asyncio.current_task()
            try:
                yield
            finally:
                del self.lock_owners[key]

    async def wait_for_started(self, count: int) -> None:
        if self.events_started >= count:
            return
        event = self._start_waiters.setdefault(count, asyncio.Event())
        await event.wait()

    async def wait_for_completed(self, count: int) -> None:
        if self.events_completed >= count:
            return
        event = self._completion_waiters.setdefault(count, asyncio.Event())
        await event.wait()

    @staticmethod
    def _signal_waiters(
        waiters: dict[int, asyncio.Event],
        current_count: int,
    ) -> None:
        for count, event in tuple(waiters.items()):
            if current_count >= count:
                event.set()
                del waiters[count]


class LockCheckingMemoryStorage(MemoryStorage):
    def __init__(self, registry: TaskTrackingRegistry) -> None:
        super().__init__()
        self.registry = registry
        self.allow_setup_writes = True
        self.mutation_tasks: list[asyncio.Task | None] = []

    def _assert_middleware_lock(self, key: StorageKey) -> None:
        if self.allow_setup_writes:
            return
        task = asyncio.current_task()
        assert self.registry.lock_owners.get(key) is task
        self.mutation_tasks.append(task)

    async def set_state(self, key: StorageKey, state: str | None = None) -> None:
        self._assert_middleware_lock(key)
        await super().set_state(key, state)

    async def set_data(self, key: StorageKey, data: dict) -> None:
        self._assert_middleware_lock(key)
        await super().set_data(key, data)


class CloseCheckingMemoryStorage(LockCheckingMemoryStorage):
    def __init__(self, registry: TaskTrackingRegistry) -> None:
        super().__init__(registry)
        self.closed = False

    async def set_state(
        self,
        key: StorageKey,
        state: str | None = None,
    ) -> None:
        assert not self.closed
        await super().set_state(key, state)

    async def set_data(self, key: StorageKey, data: dict) -> None:
        assert not self.closed
        await super().set_data(key, data)

    async def close(self) -> None:
        assert not any(
            task.get_name() == "mafia-advocate-debounce" and not task.done()
            for task in asyncio.all_tasks()
        )
        self.closed = True


@dataclass
class AppParts:
    dispatcher: Dispatcher
    bot: Bot
    router: Router
    session: RecordingTelegramSession
    storage: LockCheckingMemoryStorage
    registry: TaskTrackingRegistry
    sleep: ControlledSleep
    key: StorageKey
    lifecycle: MafiaFsmLifecycle
    middleware: "RecordingMafiaFsmMiddleware"
    preferences: UserModulePreferenceService
    preference_repository: "MutablePreferenceRepository"
    internal_marker: object
    zov_callbacks: list[str | None]


class MutablePreferenceRepository:
    def __init__(self, active_module: str = "mafia") -> None:
        self.active_module = active_module
        self.reads: list[int] = []

    async def get_active_module(self, user_id: int) -> str:
        self.reads.append(user_id)
        return self.active_module

    async def set_active_module(self, user_id: int, active_module: str) -> None:
        self.active_module = active_module


class RecordingMafiaFsmMiddleware(MafiaFsmMiddleware):
    def __init__(self, registry: TaskTrackingRegistry) -> None:
        super().__init__(registry)
        self.keys: list[StorageKey] = []

    async def __call__(self, handler, event, data):
        state = data.get("state")
        if isinstance(state, FSMContext):
            self.keys.append(state.key)
        return await super().__call__(handler, event, data)


class _TestUserSettings:
    async def register_dm_user(self, user_id: int) -> None:
        return None


def _wire_advocate_runtime(
    *,
    bot: Bot,
    storage: BaseStorage,
    dispatcher: Dispatcher,
    registry: TaskTrackingRegistry,
    lifecycle: MafiaFsmLifecycle,
    sleep: ControlledSleep,
):
    preference_repository = MutablePreferenceRepository()
    preferences = UserModulePreferenceService(preference_repository)
    dispatcher.update.outer_middleware(
        ModuleRoutingSnapshotMiddleware(preferences)
    )

    zov_callbacks: list[str | None] = []
    group_router = Router(name="group")
    private_router = Router(name="private")

    @private_router.callback_query()
    async def zov_callback(callback: types.CallbackQuery) -> None:
        zov_callbacks.append(callback.data)

    internal_marker = object()
    middleware = RecordingMafiaFsmMiddleware(registry)
    mafia_root = create_mafia_root_router(
        bot=bot,
        storage=storage,
        dispatcher=dispatcher,
        middleware=middleware,
        lifecycle=lifecycle,
        internal_marker=internal_marker,
        sleep=sleep,
    )
    system_router = create_system_router(
        preferences=preferences,
        settings=_TestUserSettings(),
        group_router=group_router,
        private_router=private_router,
        mafia_root_router=mafia_root,
        internal_marker=internal_marker,
    )
    dispatcher.include_router(system_router)
    return (
        system_router,
        middleware,
        preferences,
        preference_repository,
        internal_marker,
        zov_callbacks,
    )


@pytest.fixture
def contract() -> dict[str, Any]:
    path = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "mafia_behavior_contract.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))["advocate"]


@pytest.fixture
async def app_parts():
    registry = TaskTrackingRegistry()
    storage = LockCheckingMemoryStorage(registry)
    session = RecordingTelegramSession()
    bot = Bot(token="123456789:TEST_TOKEN_12345", session=session)
    dispatcher = Dispatcher(
        storage=storage,
        fsm_strategy=FSMStrategy.USER_IN_CHAT,
    )
    sleep = ControlledSleep()
    lifecycle = MafiaFsmLifecycle()
    (
        router,
        middleware,
        preferences,
        preference_repository,
        internal_marker,
        zov_callbacks,
    ) = _wire_advocate_runtime(
        bot=bot,
        storage=storage,
        dispatcher=dispatcher,
        registry=registry,
        lifecycle=lifecycle,
        sleep=sleep,
    )

    key = StorageKey(bot_id=bot.id, chat_id=55, user_id=55)
    await FSMContext(storage, key).update_data(**{MAIN_MESSAGE_ID_KEY: 1})
    session.seed_message(bot, chat_id=55, message_id=1, text="Main screen")
    storage.allow_setup_writes = False

    yield AppParts(
        dispatcher=dispatcher,
        bot=bot,
        router=router,
        session=session,
        storage=storage,
        registry=registry,
        sleep=sleep,
        key=key,
        lifecycle=lifecycle,
        middleware=middleware,
        preferences=preferences,
        preference_repository=preference_repository,
        internal_marker=internal_marker,
        zov_callbacks=zov_callbacks,
    )
    await lifecycle.shutdown()
    await bot.session.close()


def _user() -> types.User:
    return types.User(id=55, is_bot=False, first_name="Игрок")


def _source_message(
    message_id: int,
    bot: Bot,
    *,
    text: str | None = None,
    caption: str | None = None,
) -> types.Message:
    return types.Message(
        message_id=message_id,
        date=datetime.now(timezone.utc),
        chat=types.Chat(id=55, type="private"),
        from_user=_user(),
        text=text,
        caption=caption,
    ).as_(bot)


async def _feed_message(
    app: AppParts,
    message: types.Message,
    update_id: int,
) -> Any:
    return await app.dispatcher.feed_update(
        app.bot,
        types.Update(update_id=update_id, message=message),
    )


async def _feed_callback(
    app: AppParts,
    data: str,
    update_id: int,
) -> Any:
    callback = types.CallbackQuery(
        id=f"callback-{update_id}",
        from_user=_user(),
        chat_instance="private-chat",
        message=app.session.messages[(55, 1)],
        data=data,
    ).as_(app.bot)
    return await app.dispatcher.feed_update(
        app.bot,
        types.Update(update_id=update_id, callback_query=callback),
    )


@pytest.mark.asyncio
async def test_internal_advocate_update_preserves_full_fsm_key_after_module_switch(
    app_parts,
):
    app = app_parts
    business_connection_id = "business-connection-55"
    message = types.Message(
        message_id=9,
        date=datetime.now(timezone.utc),
        chat=types.Chat(id=55, type="private"),
        from_user=_user(),
        business_connection_id=business_connection_id,
        text="probe",
    ).as_(app.bot)
    callback = types.CallbackQuery(
        id="source-business-callback",
        from_user=_user(),
        chat_instance="private-chat",
        message=message,
        data="num:1",
    ).as_(app.bot)
    await app.dispatcher.feed_update(
        app.bot,
        types.Update(update_id=90, callback_query=callback).as_(app.bot),
    )

    source_key = app.middleware.keys[-1]
    session_key = _session_key(FSMContext(app.storage, source_key))
    assert source_key.business_connection_id == business_connection_id
    await app.preferences.set_active_module(55, "zovbot")

    events_before = len(app.middleware.keys)
    internal_update = _internal_debounce_update(app.bot, session_key)
    pending_token = object()
    await app.dispatcher.feed_update(
        app.bot,
        internal_update,
        **{
            ADVOCATE_INTERNAL_MARKER_KEY: app.internal_marker,
            "session_key": session_key,
            "pending_token": pending_token,
        },
    )

    assert len(app.middleware.keys) == events_before + 1
    assert app.middleware.keys[-1] == source_key
    assert session_key.business_connection_id == business_connection_id
    assert session_key.destiny == source_key.destiny
    assert app.zov_callbacks == []


async def _start_advocate(app: AppParts, update_id: int = 1) -> None:
    await _feed_callback(app, "advocate_help", update_id)


async def _submit_players(
    app: AppParts,
    raw_text: str,
    update_id: int = 2,
    *,
    caption: bool = False,
) -> types.Message:
    await _feed_message(
        app,
        _source_message(
            update_id,
            app.bot,
            text=None if caption else raw_text,
            caption=raw_text if caption else None,
        ),
        update_id,
    )
    return app.session.messages[(55, 1)]


def _inline_rows(markup: types.InlineKeyboardMarkup):
    return [
        [(button.text, button.callback_data) for button in row]
        for row in markup.inline_keyboard
    ]


def _summary_edits(session: RecordingTelegramSession) -> list[EditMessageText]:
    return [
        method
        for method in session.calls
        if isinstance(method, EditMessageText)
        and method.text.startswith("❌ <b>")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("thread_id", "business_connection_id", "destiny"),
    [
        (None, None, "default"),
        (17, None, "default"),
        (None, "business-55", "default"),
        (None, None, "mafia-custom"),
    ],
)
async def test_advocate_ports_preserve_full_storage_key(
    thread_id,
    business_connection_id,
    destiny,
):
    registry = TaskTrackingRegistry()
    storage = LockCheckingMemoryStorage(registry)
    session = RecordingTelegramSession()
    bot = Bot(token="123456789:TEST_TOKEN_12345", session=session)
    key = StorageKey(
        bot_id=bot.id,
        chat_id=55,
        user_id=55,
        thread_id=thread_id,
        business_connection_id=business_connection_id,
        destiny=destiny,
    )
    state = FSMContext(storage, key)
    await state.set_state(AdvocateState.active_session)
    await state.update_data(**{MAIN_MESSAGE_ID_KEY: 1})
    session.seed_message(bot, chat_id=55, message_id=1, text="Main screen")
    storage.allow_setup_writes = False

    session_key = _session_key(state)
    assert _storage_key(session_key) == key
    session_port = _FsmAdvocateSessionPort(storage)
    response_port = _FsmAdvocateResponsePort(bot, storage)

    async def protected_handler(event, data):
        assert await session_port.get_session(session_key) is None
        await session_port.save_session(
            session_key,
            AdvocateSession(players=("Alice", "Bob")),
        )
        await response_port.publish(
            session_key,
            build_advocate_summary(("Alice", "Bob"), ()),
        )

    try:
        await MafiaFsmMiddleware(registry)(
            protected_handler,
            types.TelegramObject(),
            {"state": state},
        )
        assert registry.snapshot()[0][0] == key
        assert storage.mutation_tasks
        assert all(task is not None for task in storage.mutation_tasks)
        assert (await state.get_data())["players"] == ("Alice", "Bob")
    finally:
        await bot.session.close()


async def _build_lifecycle_app():
    registry = TaskTrackingRegistry()
    storage = CloseCheckingMemoryStorage(registry)
    lifecycle = MafiaFsmLifecycle()
    fsm_storage = MafiaFsmStorage(storage, lifecycle)
    session = RecordingTelegramSession()
    bot = Bot(token="123456789:TEST_TOKEN_12345", session=session)
    dispatcher = Dispatcher(
        storage=fsm_storage,
        fsm_strategy=FSMStrategy.USER_IN_CHAT,
    )
    sleep = ControlledSleep()
    (
        router,
        middleware,
        preferences,
        preference_repository,
        internal_marker,
        zov_callbacks,
    ) = _wire_advocate_runtime(
        bot=bot,
        storage=fsm_storage,
        dispatcher=dispatcher,
        registry=registry,
        lifecycle=lifecycle,
        sleep=sleep,
    )

    key = StorageKey(bot_id=bot.id, chat_id=55, user_id=55)
    await FSMContext(fsm_storage, key).update_data(**{MAIN_MESSAGE_ID_KEY: 1})
    session.seed_message(bot, chat_id=55, message_id=1, text="Main screen")
    storage.allow_setup_writes = False

    return (
        AppParts(
            dispatcher=dispatcher,
            bot=bot,
            router=router,
            session=session,
            storage=storage,
            registry=registry,
            sleep=sleep,
            key=key,
            lifecycle=lifecycle,
            middleware=middleware,
            preferences=preferences,
            preference_repository=preference_repository,
            internal_marker=internal_marker,
            zov_callbacks=zov_callbacks,
        ),
        fsm_storage,
        lifecycle,
    )


@pytest.mark.asyncio
async def test_pending_debounce_is_awaited_before_fsm_storage_closes():
    app, fsm_storage, _lifecycle = await _build_lifecycle_app()
    try:
        await _start_advocate(app)
        await _submit_players(app, "1. Alice\n2. Bob")
        await _feed_message(app, _source_message(3, app.bot, text="Alice"), 3)
        await app.sleep.wait_for_calls(1)

        await fsm_storage.close()

        assert app.sleep._releases[0].cancelled()
        assert app.storage.closed
        assert not any(
            task.get_name() == "mafia-advocate-debounce" and not task.done()
            for task in asyncio.all_tasks()
        )
    finally:
        await app.lifecycle.shutdown()
        await app.bot.session.close()


@pytest.mark.asyncio
async def test_active_debounce_publication_finishes_before_fsm_storage_closes():
    app, fsm_storage, lifecycle = await _build_lifecycle_app()
    shutdown_callback_started = asyncio.Event()

    async def mark_shutdown_started() -> None:
        shutdown_callback_started.set()

    lifecycle.register_shutdown_callback(mark_shutdown_started)
    try:
        await _start_advocate(app)
        await _submit_players(app, "1. Alice\n2. Bob")
        app.session.block_edit = True
        await _feed_message(app, _source_message(3, app.bot, text="Alice"), 3)
        await app.sleep.wait_for_calls(1)
        app.sleep.release(0)
        await app.session.edit_entered.wait()

        close_task = asyncio.create_task(fsm_storage.close())
        await shutdown_callback_started.wait()
        assert not app.storage.closed
        assert not close_task.done()

        app.session.edit_release.set()
        await close_task

        assert app.storage.closed
        assert not any(
            task.get_name() == "mafia-advocate-debounce" and not task.done()
            for task in asyncio.all_tasks()
        )
        assert app.registry.last_activity(app.key) is not None
    finally:
        app.session.edit_release.set()
        await app.lifecycle.shutdown()
        await app.bot.session.close()


@pytest.mark.asyncio
async def test_advocate_start_and_caption_list_match_contract(app_parts, contract):
    app = app_parts
    await _start_advocate(app)

    start_screen = app.session.messages[(55, 1)]
    assert start_screen.text == contract["golden_texts"]["start"]
    assert await FSMContext(app.storage, app.key).get_state() == (
        AdvocateState.waiting_for_players_list.state
    )

    valid_text = await _submit_players(
        app,
        "1. Alice's & <Admin>\n2. Bob",
        caption=True,
    )
    assert valid_text.text == contract["golden_texts"]["valid_list_header"].format(
        count=2,
        numbered_players="1. Alice's &amp; &lt;Admin&gt;\n2. Bob",
    )
    assert _inline_rows(valid_text.reply_markup) == [
        [("🔄 Сбросить / Новая игра", "advocate_reset")],
        [(BACK_TEXT, "navigation_back")],
    ]

    state = FSMContext(app.storage, app.key)
    assert await state.get_state() == AdvocateState.active_session.state
    data = await state.get_data()
    assert data["players"] == ("Alice's & <Admin>", "Bob")
    assert data["all_excluded"] == ()
    assert app.registry.last_activity(app.key) is not None
    assert app.storage.mutation_tasks


@pytest.mark.asyncio
@pytest.mark.parametrize("raw_text", ["Alice", "1: Alice"])
async def test_advocate_rejects_invalid_initial_lists(app_parts, contract, raw_text):
    app = app_parts
    await _start_advocate(app)

    screen = await _submit_players(app, raw_text)

    assert screen.text == contract["golden_texts"]["invalid_list"]
    state = FSMContext(app.storage, app.key)
    assert await state.get_state() == AdvocateState.waiting_for_players_list.state
    assert "players" not in await state.get_data()


@pytest.mark.asyncio
async def test_advocate_unicode_username_and_html_results_are_accumulated(
    app_parts,
):
    app = app_parts
    await _start_advocate(app)
    await _submit_players(
        app,
        "1. Álice\n2. Player @mafia_42\n3. Bob & Co",
    )

    await _feed_message(app, _source_message(3, app.bot, text="Alice"), 3)
    await app.sleep.wait_for_calls(1)
    await _feed_message(app, _source_message(4, app.bot, text="mafia42"), 4)
    await app.sleep.wait_for_calls(2)

    app.sleep.release(0)
    await app.registry.wait_for_completed(app.registry.events_completed + 1)
    app.sleep.release(1)
    await app.registry.wait_for_completed(app.registry.events_completed + 1)

    expected = build_advocate_summary(
        ("Bob & Co",),
        ("Álice", "Player @mafia_42"),
    )
    screen = app.session.messages[(55, 1)]
    assert screen.text == expected.text
    assert "Bob &amp; Co" in screen.text
    assert len(_summary_edits(app.session)) == 1
    data = await FSMContext(app.storage, app.key).get_data()
    assert data["players"] == ("Bob & Co",)
    assert data["all_excluded"] == ("Álice", "Player @mafia_42")
    assert app.sleep.delays == [BATCH_DEBOUNCE_DELAY, BATCH_DEBOUNCE_DELAY]


@pytest.mark.asyncio
async def test_advocate_concurrent_updates_are_serialized_and_publish_latest_once(
    app_parts,
):
    app = app_parts
    await _start_advocate(app)
    await _submit_players(app, "1. Alice\n2. Bob\n3. Carol")

    app.session.block_delete = True
    first = asyncio.create_task(
        _feed_message(app, _source_message(3, app.bot, text="Alice"), 3)
    )
    await app.session.delete_entered.wait()
    second = asyncio.create_task(
        _feed_message(app, _source_message(4, app.bot, text="Bob"), 4)
    )
    await app.registry.wait_for_started(4)
    app.session.delete_release.set()
    await asyncio.gather(first, second)
    await app.sleep.wait_for_calls(2)

    app.sleep.release(0)
    await app.registry.wait_for_completed(app.registry.events_completed + 1)
    assert _summary_edits(app.session) == []
    app.sleep.release(1)
    await app.registry.wait_for_completed(app.registry.events_completed + 1)

    data = await FSMContext(app.storage, app.key).get_data()
    assert data["players"] == ("Carol",)
    assert data["all_excluded"] == ("Alice", "Bob")
    assert len(_summary_edits(app.session)) == 1
    assert app.session.messages[(55, 1)].text == build_advocate_summary(
        ("Carol",),
        ("Alice", "Bob"),
    ).text
    assert app.storage.mutation_tasks


@pytest.mark.asyncio
async def test_advocate_unchanged_events_do_not_schedule_or_redraw(app_parts):
    app = app_parts
    await _start_advocate(app)
    await _submit_players(app, "1. Alice\n2. Bob")

    await _feed_message(app, _source_message(3, app.bot, text="Alice"), 3)
    await app.sleep.wait_for_calls(1)
    await _feed_message(app, _source_message(4, app.bot, text="unrelated text"), 4)
    await _feed_message(app, _source_message(5, app.bot, text="Alice"), 5)
    assert len(app.sleep.delays) == 1

    app.sleep.release(0)
    await app.registry.wait_for_completed(app.registry.events_completed + 1)
    assert len(_summary_edits(app.session)) == 1
    await _feed_message(app, _source_message(6, app.bot, text="Alice"), 6)
    assert len(app.sleep.delays) == 1
    assert len(_summary_edits(app.session)) == 1
    assert app.session.messages[(55, 1)].text == build_advocate_summary(
        ("Bob",),
        ("Alice",),
    ).text


@pytest.mark.asyncio
async def test_advocate_deferred_telegram_edit_failure_uses_screen_fallback(app_parts):
    app = app_parts
    await _start_advocate(app)
    await _submit_players(app, "1. Alice\n2. Bob")

    app.session.failures.append(
        (EditMessageText, TelegramBadRequest, "message to edit not found")
    )
    await _feed_message(app, _source_message(3, app.bot, text="Alice"), 3)
    await app.sleep.wait_for_calls(1)
    app.sleep.release(0)
    await app.registry.wait_for_completed(app.registry.events_completed + 1)

    summary = build_advocate_summary(("Bob",), ("Alice",))
    assert app.session.sent_messages[-1].text == summary.text
    data = await FSMContext(app.storage, app.key).get_data()
    assert data["main_message_id"] == app.session.sent_messages[-1].message_id
    assert data["players"] == ("Bob",)
    assert data["all_excluded"] == ("Alice",)
    assert data["_navigation_current_screen"]["text"] == summary.text


@pytest.mark.asyncio
async def test_advocate_reset_invalidates_pending_debounce_and_returns_to_waiting(
    app_parts,
    contract,
):
    app = app_parts
    await _start_advocate(app)
    await _submit_players(app, "1. Alice\n2. Bob")
    await _feed_message(app, _source_message(3, app.bot, text="Alice"), 3)
    await app.sleep.wait_for_calls(1)

    await _feed_callback(app, "advocate_reset", 4)
    reset_screen = app.session.messages[(55, 1)]
    assert reset_screen.text == contract["golden_texts"]["reset"]
    assert _inline_rows(reset_screen.reply_markup) == [[(HOME_TEXT, HOME_CALLBACK)]]
    assert (
        await FSMContext(app.storage, app.key).get_state()
        == AdvocateState.waiting_for_players_list.state
    )

    app.sleep.release(0)
    await app.registry.wait_for_completed(app.registry.events_completed + 1)
    assert len(_summary_edits(app.session)) == 0
    assert await FSMContext(app.storage, app.key).get_state() == (
        AdvocateState.waiting_for_players_list.state
    )
