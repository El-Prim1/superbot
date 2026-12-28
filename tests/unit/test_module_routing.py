import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest
from aiogram import Bot, Dispatcher, Router
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    Chat,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)

from handlers.module_routing import (
    SYSTEM_SELECTOR_CALLBACK_PREFIX,
    CallbackOwner,
    ModuleRoutingSnapshot,
    ModuleRoutingSnapshotMiddleware,
    classify_callback_data,
)
from handlers.mafia.ui.keyboards import (
    build_keyboard_for_true_mafia,
    get_advocate_menu_kb,
    get_advocate_reset_keyboard,
    get_advocate_start_keyboard,
    get_copy_keyboard,
    get_dump_menu_keyboard,
    get_lists_collect_keyboard,
    get_number_keyboard,
    get_reveal_role_keyboard,
    get_template_selection_keyboard,
)
from infrastructure.telegram.keyboards import (
    back_to_menu_keyboard,
    chat_detail_keyboard,
    chats_menu_keyboard,
    convene_dm_keyboard,
    global_mute_confirmation_keyboard,
    main_menu_keyboard,
    settings_keyboard,
    settings_placeholder_keyboard,
)
from services.module_preferences.ports import ActiveModule
from services.module_preferences.service import UserModulePreferenceService


class InMemoryPreferenceRepository:
    def __init__(self) -> None:
        self.preferences: dict[int, str] = {}
        self.reads: list[int] = []
        self.read_gate: asyncio.Event | None = None
        self.concurrent_results: tuple[ActiveModule, ...] = ()

    async def get_active_module(self, user_id: int) -> str:
        call_number = len(self.reads)
        self.reads.append(user_id)
        if self.read_gate is not None:
            await self.read_gate.wait()
        if self.concurrent_results:
            return self.concurrent_results[call_number]
        return self.preferences.get(user_id, "zovbot")

    async def set_active_module(
        self,
        user_id: int,
        active_module: str,
    ) -> None:
        self.preferences[user_id] = active_module


def _callback_data(markup: InlineKeyboardMarkup) -> list[str]:
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data is not None
    ]


def _zovbot_keyboards() -> tuple[InlineKeyboardMarkup, ...]:
    chats = [
        {"chat_id": index, "title": f"Chat {index}", "mode": "both"}
        for index in range(1, 7)
    ]
    return (
        main_menu_keyboard(),
        back_to_menu_keyboard(),
        chats_menu_keyboard(chats),
        chat_detail_keyboard(42),
        global_mute_confirmation_keyboard(),
        settings_placeholder_keyboard(),
        convene_dm_keyboard(42),
        settings_keyboard(chats, include_back=True),
    )


def _mafia_keyboards() -> tuple[InlineKeyboardMarkup, ...]:
    return (
        get_reveal_role_keyboard(),
        get_number_keyboard(),
        build_keyboard_for_true_mafia(),
        get_dump_menu_keyboard({}),
        get_lists_collect_keyboard(),
        get_advocate_start_keyboard(),
        get_advocate_menu_kb(),
        get_advocate_reset_keyboard(),
        get_copy_keyboard("copy text"),
        get_template_selection_keyboard(1, "template"),
    )


def _message_update(
    *,
    update_id: int,
    user_id: int,
    chat_type: str = "private",
) -> Update:
    chat_id = user_id if chat_type == "private" else -100_000 - user_id
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(timezone.utc),
            chat=Chat(id=chat_id, type=chat_type),
            from_user=User(id=user_id, is_bot=False, first_name="User"),
            text="test",
        ),
    )


def _callback_update(
    *,
    update_id: int,
    user_id: int,
    callback_data: str,
    chat_type: str = "private",
) -> Update:
    chat_id = user_id if chat_type == "private" else -100_000 - user_id
    user = User(id=user_id, is_bot=False, first_name="User")
    message = Message(
        message_id=update_id,
        date=datetime.now(timezone.utc),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=user,
        text="test",
    )
    return Update(
        update_id=update_id,
        callback_query=CallbackQuery(
            id=f"callback-{update_id}",
            from_user=user,
            chat_instance="test",
            message=message,
            data=callback_data,
        ),
    )


def _dispatcher_with_snapshot_capture(
    preferences: UserModulePreferenceService,
    captured: list[tuple[int | str, ModuleRoutingSnapshot | None]],
    *,
    before_capture: Callable[[], Awaitable[None]] | None = None,
) -> tuple[Bot, Dispatcher]:
    bot = Bot(token="123456:TEST_TOKEN")
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.update.outer_middleware(ModuleRoutingSnapshotMiddleware(preferences))
    router = Router(name="routing-snapshot-test")

    @router.message()
    async def capture_message(
        message: Message,
        routing_snapshot: ModuleRoutingSnapshot | None,
    ) -> None:
        if before_capture is not None:
            await before_capture()
        captured.append((message.message_id, routing_snapshot))

    @router.callback_query()
    async def capture_callback(
        callback: CallbackQuery,
        routing_snapshot: ModuleRoutingSnapshot | None,
    ) -> None:
        captured.append((callback.id, routing_snapshot))

    dispatcher.include_router(router)
    return bot, dispatcher


@pytest.mark.parametrize(
    ("callback_data", "owner"),
    [
        ("system:select:zovbot", CallbackOwner.SYSTEM),
        ("system:select:mafia", CallbackOwner.SYSTEM),
        ("menu:unknown-action", CallbackOwner.ZOVBOT),
        ("mode:any-value", CallbackOwner.ZOVBOT),
        ("mute:any-value", CallbackOwner.ZOVBOT),
        ("global_mute", CallbackOwner.ZOVBOT),
        ("role:any-role", CallbackOwner.MAFIA),
        ("num:1", CallbackOwner.MAFIA),
        ("select_role:any-role", CallbackOwner.MAFIA),
        ("select_tmpl:1", CallbackOwner.MAFIA),
        ("dummy_reveal", CallbackOwner.MAFIA),
        ("make_list", CallbackOwner.MAFIA),
        ("list_ready", CallbackOwner.MAFIA),
        ("dump_list_ready", CallbackOwner.MAFIA),
        ("dump_list_reset", CallbackOwner.MAFIA),
        ("advocate_help", CallbackOwner.MAFIA),
        ("advocate_reset", CallbackOwner.MAFIA),
        ("__advocate_debounce_flush__", CallbackOwner.MAFIA),
        ("navigation_back", CallbackOwner.MAFIA),
        ("back_main_menu", CallbackOwner.MAFIA),
        ("system:selectish:mafia", CallbackOwner.UNKNOWN),
        ("unowned:callback", CallbackOwner.UNKNOWN),
        (None, CallbackOwner.UNKNOWN),
    ],
)
def test_callback_data_is_classified_by_explicit_owner(callback_data, owner):
    assert classify_callback_data(callback_data) is owner


def test_selector_namespace_does_not_overlap_current_module_callbacks():
    module_callbacks = [
        callback_data
        for markup in (*_zovbot_keyboards(), *_mafia_keyboards())
        for callback_data in _callback_data(markup)
    ]

    assert SYSTEM_SELECTOR_CALLBACK_PREFIX == "system:select:"
    assert all(
        not callback_data.startswith(SYSTEM_SELECTOR_CALLBACK_PREFIX)
        for callback_data in module_callbacks
    )
    assert all(
        classify_callback_data(callback_data) is not CallbackOwner.SYSTEM
        for callback_data in module_callbacks
    )


@pytest.mark.parametrize(
    ("keyboards", "expected_owner"),
    [
        (_zovbot_keyboards, CallbackOwner.ZOVBOT),
        (_mafia_keyboards, CallbackOwner.MAFIA),
    ],
)
def test_every_callback_from_module_keyboards_has_that_owner(
    keyboards,
    expected_owner,
):
    callback_data = [
        value
        for markup in keyboards()
        for value in _callback_data(markup)
    ]

    assert callback_data
    assert all(
        classify_callback_data(value) is expected_owner
        for value in callback_data
    )


async def test_private_update_uses_preference_snapshot_once_and_keeps_it_immutable():
    repository = InMemoryPreferenceRepository()
    repository.preferences[101] = "mafia"
    service = UserModulePreferenceService(repository)
    captured: list[tuple[int | str, ModuleRoutingSnapshot | None]] = []

    async def switch_preference_during_handling() -> None:
        await service.set_active_module(101, "zovbot")

    bot, dispatcher = _dispatcher_with_snapshot_capture(
        service,
        captured,
        before_capture=switch_preference_during_handling,
    )
    try:
        await dispatcher.feed_update(
            bot,
            _message_update(update_id=1, user_id=101).as_(bot),
        )
    finally:
        await bot.session.close()

    snapshot = captured[0][1]
    assert snapshot == ModuleRoutingSnapshot(user_id=101, active_module="mafia")
    assert repository.reads == [101]
    with pytest.raises(FrozenInstanceError):
        setattr(snapshot, "active_module", "zovbot")


async def test_missing_preference_uses_repository_default_zovbot():
    repository = InMemoryPreferenceRepository()
    service = UserModulePreferenceService(repository)
    captured: list[tuple[int | str, ModuleRoutingSnapshot | None]] = []
    bot, dispatcher = _dispatcher_with_snapshot_capture(service, captured)
    try:
        await dispatcher.feed_update(
            bot,
            _message_update(update_id=2, user_id=202).as_(bot),
        )
    finally:
        await bot.session.close()

    assert captured[0][1] == ModuleRoutingSnapshot(
        user_id=202,
        active_module="zovbot",
    )
    assert repository.reads == [202]


async def test_parallel_updates_for_same_user_get_independent_snapshots():
    repository = InMemoryPreferenceRepository()
    repository.read_gate = asyncio.Event()
    repository.concurrent_results = ("zovbot", "mafia")
    service = UserModulePreferenceService(repository)
    captured: list[tuple[int | str, ModuleRoutingSnapshot | None]] = []
    bot, dispatcher = _dispatcher_with_snapshot_capture(service, captured)
    try:
        first = asyncio.create_task(
            dispatcher.feed_update(
                bot,
                _message_update(update_id=10, user_id=303).as_(bot),
            )
        )
        second = asyncio.create_task(
            dispatcher.feed_update(
                bot,
                _message_update(update_id=11, user_id=303).as_(bot),
            )
        )
        group = asyncio.create_task(
            dispatcher.feed_update(
                bot,
                _message_update(
                    update_id=12,
                    user_id=303,
                    chat_type="supergroup",
                ).as_(bot),
            )
        )
        await asyncio.sleep(0)
        repository.read_gate.set()
        await asyncio.gather(first, second, group)
    finally:
        await bot.session.close()

    snapshots = {update_id: snapshot for update_id, snapshot in captured}
    first_snapshot = snapshots[10]
    second_snapshot = snapshots[11]
    assert isinstance(first_snapshot, ModuleRoutingSnapshot)
    assert isinstance(second_snapshot, ModuleRoutingSnapshot)
    assert first_snapshot is not second_snapshot
    assert {first_snapshot.active_module, second_snapshot.active_module} == {
        "zovbot",
        "mafia",
    }
    assert first_snapshot.user_id == second_snapshot.user_id == 303
    assert snapshots[12] is None
    assert repository.reads == [303, 303]


async def test_private_callback_reads_preference_once_and_group_callback_skips_it():
    repository = InMemoryPreferenceRepository()
    repository.preferences[404] = "mafia"
    service = UserModulePreferenceService(repository)
    captured: list[tuple[int | str, ModuleRoutingSnapshot | None]] = []
    bot, dispatcher = _dispatcher_with_snapshot_capture(service, captured)
    try:
        await dispatcher.feed_update(
            bot,
            _callback_update(
                update_id=20,
                user_id=404,
                callback_data="num:3",
            ).as_(bot),
        )
        await dispatcher.feed_update(
            bot,
            _callback_update(
                update_id=21,
                user_id=404,
                callback_data="num:3",
                chat_type="group",
            ).as_(bot),
        )
    finally:
        await bot.session.close()

    assert captured[0][1] == ModuleRoutingSnapshot(
        user_id=404,
        active_module="mafia",
    )
    assert captured[1][1] is None
    assert repository.reads == [404]
