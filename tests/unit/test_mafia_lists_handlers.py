import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from aiogram import Bot, Dispatcher, types
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageText,
    SendMessage,
)

from handlers.mafia.lists import create_lists_router
from handlers.mafia.lists_states import CreateList
from handlers.mafia.middleware import MafiaFsmMiddleware
from handlers.mafia.screens import MAIN_MESSAGE_ID_KEY
from handlers.mafia.ui import texts
from handlers.mafia.ui.keyboards import (
    build_keyboard_for_true_mafia,
    get_dump_menu_keyboard,
    get_lists_collect_keyboard,
)
from handlers.mafia.ui.navigation import BACK_CALLBACK, BACK_TEXT, HOME_CALLBACK
from infrastructure.mafia.fsm_activity import MafiaSessionActivityRegistry


@pytest.fixture(scope="module")
def contract() -> dict[str, Any]:
    path = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "mafia_behavior_contract.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))["lists"]


class LocalTelegramSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[Any] = []
        self.messages: dict[tuple[int, int], types.Message] = {}
        self.sent_messages: list[types.Message] = []
        self.deleted_message_ids: list[int] = []
        self.next_message_id = 100
        self.failures: list[tuple[type, type[Exception], str]] = []
        self.block_method: type | None = None
        self.block_entered = asyncio.Event()
        self.block_release = asyncio.Event()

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

        if self.block_method and isinstance(method, self.block_method):
            self.block_method = None
            self.block_entered.set()
            await self.block_release.wait()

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
            message = self._make_message(
                bot,
                method.chat_id,
                method.message_id,
                text=method.text,
                reply_markup=method.reply_markup,
            )
            self.messages[(message.chat.id, message.message_id)] = message
            return message
        if isinstance(method, DeleteMessage):
            self.deleted_message_ids.append(method.message_id)
            return True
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


class TaskTrackingRegistry(MafiaSessionActivityRegistry):
    def __init__(self) -> None:
        super().__init__()
        self.lock_owners: dict[StorageKey, asyncio.Task | None] = {}
        self.events_started = 0
        self.second_event_started = asyncio.Event()

    def begin_event(self, key: StorageKey) -> None:
        super().begin_event(key)
        self.events_started += 1
        if self.events_started >= 2:
            self.second_event_started.set()

    @asynccontextmanager
    async def session_lock(self, key: StorageKey):
        async with super().session_lock(key):
            self.lock_owners[key] = asyncio.current_task()
            try:
                yield
            finally:
                del self.lock_owners[key]


class LockCheckingMemoryStorage(MemoryStorage):
    def __init__(self, registry: TaskTrackingRegistry) -> None:
        super().__init__()
        self.registry = registry
        self.allow_setup_writes = True
        self.mutation_keys: list[StorageKey] = []

    def _assert_middleware_lock(self, key: StorageKey) -> None:
        if self.allow_setup_writes:
            return
        assert self.registry.lock_owners.get(key) is asyncio.current_task()
        self.mutation_keys.append(key)

    async def set_state(self, key: StorageKey, state: str | None = None) -> None:
        self._assert_middleware_lock(key)
        await super().set_state(key, state)

    async def set_data(self, key: StorageKey, data: dict) -> None:
        self._assert_middleware_lock(key)
        await super().set_data(key, data)


@pytest.fixture
async def app_parts():
    registry = TaskTrackingRegistry()
    storage = LockCheckingMemoryStorage(registry)
    session = LocalTelegramSession()
    bot = Bot(token="123456789:TEST_TOKEN_12345", session=session)
    dispatcher = Dispatcher(storage=storage)
    router = create_lists_router()
    middleware = MafiaFsmMiddleware(registry)
    router.message.outer_middleware(middleware)
    router.callback_query.outer_middleware(middleware)
    dispatcher.include_router(router)

    key = StorageKey(bot_id=bot.id, chat_id=55, user_id=55)
    await FSMContext(storage, key).update_data(**{MAIN_MESSAGE_ID_KEY: 1})
    session.seed_message(bot, chat_id=55, message_id=1, text="Main screen")
    storage.allow_setup_writes = False

    yield dispatcher, bot, session, storage, registry, key
    await bot.session.close()


def _user() -> types.User:
    return types.User(id=55, is_bot=False, first_name="Игрок")


def _source_message(
    message_id: int,
    *,
    text: str | None = None,
    caption: str | None = None,
    forward_origin: Any = None,
) -> types.Message:
    return types.Message(
        message_id=message_id,
        date=datetime.now(timezone.utc),
        chat=types.Chat(id=55, type="private"),
        from_user=_user(),
        text=text,
        caption=caption,
        forward_origin=forward_origin,
    )


async def _feed_message(
    dispatcher: Dispatcher,
    bot: Bot,
    message: types.Message,
    update_id: int,
) -> Any:
    return await dispatcher.feed_update(
        bot,
        types.Update(update_id=update_id, message=message),
    )


async def _feed_callback(
    dispatcher: Dispatcher,
    bot: Bot,
    data: str,
    update_id: int,
    *,
    message: types.Message | types.InaccessibleMessage | None,
) -> Any:
    callback = types.CallbackQuery(
        id=f"callback-{update_id}",
        from_user=_user(),
        chat_instance="private-chat",
        message=message,
        data=data,
    )
    return await dispatcher.feed_update(
        bot,
        types.Update(update_id=update_id, callback_query=callback),
    )


async def _start_lists(app_parts, update_id: int = 1) -> types.Message:
    dispatcher, bot, session, _, _, _ = app_parts
    await _feed_callback(
        dispatcher,
        bot,
        "make_list",
        update_id,
        message=session.messages[(55, 1)],
    )
    return session.messages[(55, 1)]


async def _load_dump(
    app_parts,
    text: str,
    update_id: int = 2,
    *,
    caption: bool = False,
    forward_origin: Any = None,
) -> types.Message:
    dispatcher, bot, session, _, _, _ = app_parts
    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            update_id,
            text=None if caption else text,
            caption=text if caption else None,
            forward_origin=forward_origin,
        ),
        update_id,
    )
    return session.messages[(55, 1)]


def _inline_rows(markup: types.InlineKeyboardMarkup):
    return [
        [(button.text, button.callback_data) for button in row]
        for row in markup.inline_keyboard
    ]


def _answer_methods(session: LocalTelegramSession) -> list[AnswerCallbackQuery]:
    return [
        method
        for method in session.calls
        if isinstance(method, AnswerCallbackQuery)
    ]


def _origin(kind: str, *, name: str | None = None, is_bot: bool = False):
    date = datetime.now(timezone.utc)
    if kind == "user":
        return types.MessageOriginUser(
            date=date,
            sender_user=types.User(id=201, is_bot=is_bot, first_name=name or ""),
        )
    if kind == "hidden_user":
        return types.MessageOriginHiddenUser(date=date, sender_user_name=name or "")
    if kind == "channel":
        return types.MessageOriginChannel(
            date=date,
            chat=types.Chat(id=-201, type="channel", title=name),
            message_id=9,
        )
    if kind == "chat":
        return types.MessageOriginChat(
            date=date,
            sender_chat=types.Chat(id=-201, type="supergroup", title="Source"),
            author_signature=name,
        )
    raise AssertionError(kind)


@pytest.mark.asyncio
async def test_lists_start_matches_contract_and_uses_mafia_activity_middleware(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, registry, key = app_parts
    screen = await _start_lists(app_parts)
    data = await FSMContext(storage, key).get_data()

    assert screen.text == contract["start_text"]
    assert _inline_rows(screen.reply_markup) == [
        [("✅ Готово", contract["callbacks"]["automatic_ready"])],
        [(BACK_TEXT, contract["callbacks"]["back"])],
    ]
    assert await FSMContext(storage, key).get_state() == (
        "CreateList:waiting_for_messages"
    )
    assert data["roles_dict"] == {}
    assert data["manual_list"] == []
    assert data["table_players"] == {}
    assert registry.last_activity(key) is not None
    assert len(storage.mutation_keys) >= 2
    assert set(storage.mutation_keys) == {key}
    assert _answer_methods(session)[-1].callback_query_id == "callback-1"


@pytest.mark.parametrize(
    ("text", "expected_role"),
    [
        ("мирный житель", "мж"),
        ("защита", "битый"),
        ("доктор мафия", "мафия"),
        ("обычный текст", None),
    ],
)
@pytest.mark.asyncio
async def test_automatic_roles_and_preview_match_contract(
    app_parts,
    contract,
    text,
    expected_role,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            2,
            text=text,
            forward_origin=_origin("user", name="Алиса"),
        ),
        2,
    )

    roles = await FSMContext(storage, key).get_data()
    current_roles = {"Алиса": expected_role} if expected_role else {}
    assert roles["roles_dict"] == current_roles
    assert session.messages[(55, 1)].text == contract["golden_texts"][
        "automatic_preview"
    ].format(
        count=len(current_roles),
        preview=(
            f"<blockquote>• <i><b>Алиса</b></i> — {expected_role}</blockquote>"
            if expected_role
            else "<blockquote></blockquote>"
        ),
    )
    assert await FSMContext(storage, key).get_state() == (
        "CreateList:waiting_for_messages"
    )


@pytest.mark.parametrize(
    ("origin", "expected_name"),
    [
        (_origin("user", name="Alice"), "Alice"),
        (_origin("hidden_user", name="Hidden"), "Hidden"),
        (_origin("channel", name="Channel"), "Channel"),
        (_origin("chat", name="Signature"), "Signature"),
        (_origin("chat"), "Аноним"),
    ],
)
@pytest.mark.asyncio
async def test_automatic_forward_origins_and_sender_names(
    app_parts,
    origin,
    expected_name,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    await _feed_message(
        dispatcher,
        bot,
        _source_message(2, text="мафия", forward_origin=origin),
        2,
    )

    assert (await FSMContext(storage, key).get_data())["roles_dict"] == {
        expected_name: "мафия"
    }
    assert expected_name in session.messages[(55, 1)].text


@pytest.mark.asyncio
async def test_automatic_ignores_bot_missing_origin_and_missing_sender_name(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    start_screen = await _start_lists(app_parts)
    cases = [
        _source_message(2, text="мафия"),
        _source_message(
            3,
            text="мафия",
            forward_origin=_origin("user", name="Bot", is_bot=True),
        ),
        _source_message(
            4,
            text="мафия",
            forward_origin=_origin("channel"),
        ),
        _source_message(
            5,
            text="мафия",
            forward_origin=_origin("hidden_user"),
        ),
    ]
    for index, message in enumerate(cases, start=2):
        await _feed_message(dispatcher, bot, message, index)

    assert (await FSMContext(storage, key).get_data())["roles_dict"] == {}
    assert session.messages[(55, 1)].text == start_screen.text


@pytest.mark.asyncio
async def test_caption_forwarded_automatic_input_and_non_role_preview(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            2,
            caption="обычный текст",
            forward_origin=_origin("user", name="Алиса"),
        ),
        2,
    )

    assert (await FSMContext(storage, key).get_data())["roles_dict"] == {}
    assert session.messages[(55, 1)].text == texts.LISTS_AUTOMATIC_PREVIEW_TEXT.format(
        count=0,
        preview="<blockquote></blockquote>",
    )
    assert _inline_rows(session.messages[(55, 1)].reply_markup) == [
        [("✅ Готово", "list_ready")],
        [(BACK_TEXT, BACK_CALLBACK)],
    ]


@pytest.mark.asyncio
async def test_automatic_forwarded_names_are_escaped_in_preview_and_result(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            2,
            text="мафия",
            forward_origin=_origin("user", name="<Alice & Bob>"),
        ),
        2,
    )

    assert session.messages[(55, 1)].text == texts.LISTS_AUTOMATIC_PREVIEW_TEXT.format(
        count=1,
        preview=(
            "<blockquote>• <i><b>&lt;Alice &amp; Bob&gt;</b></i> — мафия"
            "</blockquote>"
        ),
    )
    await _feed_callback(
        dispatcher,
        bot,
        "list_ready",
        3,
        message=session.messages[(55, 1)],
    )
    result = session.sent_messages[-1]

    assert result.text == (
        "✅ Игроков в списке: <b>1</b>\n\n"
        "<blockquote>•<i><b>&lt;Alice &amp; Bob&gt;</b></i> — мафия</blockquote>"
    )
    assert result.reply_markup.inline_keyboard[0][0].copy_text.text == (
        "•&lt;Alice &amp; Bob&gt; — мафия"
    )
    assert (await FSMContext(storage, key).get_data())["roles_dict"] == {}


@pytest.mark.asyncio
async def test_automatic_ready_empty_alert_and_copyable_completion(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, _, key = app_parts
    screen = await _start_lists(app_parts)
    await _feed_callback(
        dispatcher,
        bot,
        "list_ready",
        2,
        message=screen,
    )

    assert _answer_methods(session)[-1].text == (
        contract["golden_texts"]["automatic_empty_alert"]
    )
    assert _answer_methods(session)[-1].show_alert is True
    assert session.sent_messages == []
    assert await FSMContext(storage, key).get_state() == (
        "CreateList:waiting_for_messages"
    )

    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            3,
            text="мирный житель",
            forward_origin=_origin("user", name="Алиса"),
        ),
        3,
    )
    await _feed_callback(
        dispatcher,
        bot,
        "list_ready",
        4,
        message=session.messages[(55, 1)],
    )
    result = session.sent_messages[-1]

    assert result.text == (
        "✅ Игроков в списке: <b>1</b>\n\n"
        "<blockquote>•<i><b>Алиса</b></i> — мж</blockquote>"
    )
    assert result.reply_markup.inline_keyboard[0][0].copy_text.text == (
        "•Алиса — мж"
    )
    assert result.reply_markup.inline_keyboard[1][0].callback_data == HOME_CALLBACK
    data = await FSMContext(storage, key).get_data()
    assert data["roles_dict"] == {}
    assert session.messages[(55, 1)].text == (
        contract["golden_texts"]["automatic_collect_again"]
    )


@pytest.mark.asyncio
async def test_player_dump_contract_cases_and_empty_dump_never_enter_manual_state(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)

    for index, case in enumerate(contract["player_dump_cases"], start=10):
        if await FSMContext(storage, key).get_state() != (
            "CreateList:waiting_for_messages"
        ):
            await _feed_callback(
                dispatcher,
                bot,
                "make_list",
                index + 100,
                message=session.messages[(55, 1)],
            )

        await _feed_message(
            dispatcher,
            bot,
            _source_message(index, text=case["input"]),
            index,
        )
        expected = {
            int(number): name
            for number, name in case["expected"].items()
        }
        data = await FSMContext(storage, key).get_data()
        state_name = await FSMContext(storage, key).get_state()
        screen = session.messages[(55, 1)]

        if expected:
            assert state_name == "CreateList:table_dump_ready"
            assert data["table_players"] == expected
            assert data["manual_list"] == []
            assert screen.text == texts.LISTS_DUMP_LOADED_TEXT.format(
                count=len(expected)
            )
            assert [len(row) for row in screen.reply_markup.inline_keyboard] == (
                contract["player_and_action_keyboard_row_sizes"]
            )
            continue

        assert case["input"] == "31. over"
        assert state_name == "CreateList:waiting_for_messages"
        assert "table_players" not in data or data["table_players"] == {}
        assert data.get("manual_list", []) == []
        assert screen.text == texts.REVEAL_INVALID_DUMP_TEXT

        await _feed_callback(
            dispatcher,
            bot,
            "num:1",
            index + 200,
            message=screen,
        )
        data_after_number = await FSMContext(storage, key).get_data()
        assert await FSMContext(storage, key).get_state() == (
            "CreateList:waiting_for_messages"
        )
        assert data_after_number.get("selected_player_name") is None
        assert data_after_number.get("manual_list", []) == []


@pytest.mark.parametrize(
    "text",
    ["", "not a numbered player dump"],
)
@pytest.mark.asyncio
async def test_empty_and_unmatched_input_do_not_start_successful_dump_workflow(
    app_parts,
    text,
):
    dispatcher, bot, session, storage, _, key = app_parts
    start_screen = await _start_lists(app_parts)
    await _feed_message(
        dispatcher,
        bot,
        _source_message(2, text=text),
        2,
    )

    data = await FSMContext(storage, key).get_data()
    assert await FSMContext(storage, key).get_state() == (
        "CreateList:waiting_for_messages"
    )
    assert data["table_players"] == {}
    assert data["manual_list"] == []
    assert session.messages[(55, 1)].text == start_screen.text


@pytest.mark.asyncio
async def test_caption_forwarded_player_dump_takes_precedence_over_origin(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            2,
            caption="1. Alice\n30. Zoe",
            forward_origin=_origin("user", name="Forwarder"),
        ),
        2,
    )

    state = FSMContext(storage, key)
    assert await state.get_state() == "CreateList:table_dump_ready"
    assert (await state.get_data())["table_players"] == {
        1: "Alice",
        30: "Zoe",
    }
    assert session.messages[(55, 1)].text == texts.LISTS_DUMP_LOADED_TEXT.format(
        count=2
    )


@pytest.mark.asyncio
async def test_manual_player_and_role_flow_matches_contract_and_copy_keyboard(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    screen = await _load_dump(app_parts, "1. Alice\n30. Zoe")
    await _feed_callback(dispatcher, bot, "num:1", 3, message=screen)
    screen = session.messages[(55, 1)]

    assert screen.text == contract["golden_texts"]["manual_selected_player"].format(
        name="Alice"
    )
    role_keyboard = screen.reply_markup
    assert [len(row) for row in role_keyboard.inline_keyboard] == (
        contract["manual_role_keyboard_row_sizes"] + [1]
    )
    assert [
        button.callback_data
        for row in role_keyboard.inline_keyboard[:-1]
        for button in row
    ] == [f"select_role:{role}" for role in contract["manual_roles"]]
    assert _inline_rows(role_keyboard)[-1] == [(BACK_TEXT, BACK_CALLBACK)]
    await _feed_callback(
        dispatcher,
        bot,
        "select_role:мж",
        4,
        message=screen,
    )
    screen = session.messages[(55, 1)]

    data = await FSMContext(storage, key).get_data()
    assert data["manual_list"][0].raw == "• Alice — мж"
    assert data["selected_player_name"] is None
    assert screen.text == contract["golden_texts"]["manual_role_preview"].format(
        count=1,
        preview="<blockquote>• Alice — мж</blockquote>",
    )
    assert [len(row) for row in screen.reply_markup.inline_keyboard] == (
        contract["player_and_action_keyboard_row_sizes"]
    )

    await _feed_callback(dispatcher, bot, "num:30", 5, message=screen)
    await _feed_callback(
        dispatcher,
        bot,
        "select_role:маф",
        6,
        message=session.messages[(55, 1)],
    )
    await _feed_callback(
        dispatcher,
        bot,
        "dump_list_ready",
        7,
        message=session.messages[(55, 1)],
    )
    result = session.sent_messages[-1]

    assert result.text == (
        contract["golden_texts"]["manual_ready_prefix"]
        + "<blockquote>• Alice — мж\n• Zoe — маф</blockquote>"
    )
    assert result.reply_markup.inline_keyboard[0][0].copy_text.text == (
        "• Alice — мж\n• Zoe — маф"
    )
    assert result.reply_markup.inline_keyboard[1][0].callback_data == HOME_CALLBACK
    state = FSMContext(storage, key)
    assert await state.get_state() == "CreateList:table_dump_ready"
    assert (await state.get_data())["manual_list"] == []
    assert session.messages[(55, 1)].text == (
        contract["golden_texts"]["manual_ready_complete"]
    )


@pytest.mark.asyncio
async def test_manual_role_selection_requires_player_and_ready_rejects_empty_list(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    screen = await _load_dump(app_parts, "1. Alice")
    await _feed_callback(
        dispatcher,
        bot,
        "dump_list_ready",
        3,
        message=screen,
    )

    assert _answer_methods(session)[-1].text == (
        contract["golden_texts"]["manual_empty_alert"]
    )
    assert _answer_methods(session)[-1].show_alert is True

    await _feed_callback(
        dispatcher,
        bot,
        "select_role:мж",
        4,
        message=session.messages[(55, 1)],
    )
    assert _answer_methods(session)[-1].text == (
        texts.LISTS_PLAYER_NUMBER_REQUIRED_ALERT
    )
    assert (await FSMContext(storage, key).get_data())["manual_list"] == []


@pytest.mark.asyncio
async def test_manual_reset_clears_items_and_retains_loaded_players(app_parts, contract):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    screen = await _load_dump(app_parts, "1. Alice\n2. Bob")
    await _feed_callback(dispatcher, bot, "num:1", 3, message=screen)
    await _feed_callback(
        dispatcher,
        bot,
        "select_role:маф",
        4,
        message=session.messages[(55, 1)],
    )
    await _feed_callback(
        dispatcher,
        bot,
        "dump_list_reset",
        5,
        message=session.messages[(55, 1)],
    )

    data = await FSMContext(storage, key).get_data()
    assert data["manual_list"] == []
    assert data["selected_player_name"] is None
    assert data["table_players"] == {1: "Alice", 2: "Bob"}
    assert session.messages[(55, 1)].text == contract["golden_texts"][
        "manual_reset"
    ]
    assert _answer_methods(session)[-1].text == (
        contract["golden_texts"]["manual_reset_callback_answer"]
    )


@pytest.mark.asyncio
async def test_manual_player_and_role_names_are_html_escaped(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    screen = await _load_dump(app_parts, "1. <Alice & Bob>")
    await _feed_callback(dispatcher, bot, "num:1", 3, message=screen)

    assert session.messages[(55, 1)].text == (
        "<i><b>&lt;Alice &amp; Bob&gt;</b></i> является..."
    )
    await _feed_callback(
        dispatcher,
        bot,
        "select_role:мафия",
        4,
        message=session.messages[(55, 1)],
    )

    result = (await FSMContext(storage, key).get_data())["manual_list"][0]
    assert result.raw == "• <Alice & Bob> — мафия"
    assert result.html == "• &lt;Alice &amp; Bob&gt; — мафия"
    assert "&lt;Alice &amp; Bob&gt;" in session.messages[(55, 1)].text


@pytest.mark.asyncio
async def test_input_delete_api_error_does_not_interrupt_lists_processing(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    session.failures.append(
        (DeleteMessage, TelegramAPIError, "not enough rights to delete")
    )

    await _feed_message(
        dispatcher,
        bot,
        _source_message(2, text="1. Alice"),
        2,
    )

    assert await FSMContext(storage, key).get_state() == (
        "CreateList:table_dump_ready"
    )
    assert (await FSMContext(storage, key).get_data())["table_players"] == {
        1: "Alice"
    }


@pytest.mark.asyncio
async def test_result_send_api_error_preserves_manual_list_for_retry(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _start_lists(app_parts)
    screen = await _load_dump(app_parts, "1. Alice")
    await _feed_callback(dispatcher, bot, "num:1", 3, message=screen)
    await _feed_callback(
        dispatcher,
        bot,
        "select_role:мж",
        4,
        message=session.messages[(55, 1)],
    )
    session.failures.append(
        (SendMessage, TelegramBadRequest, "temporary Telegram API failure")
    )

    with pytest.raises(TelegramBadRequest):
        await _feed_callback(
            dispatcher,
            bot,
            "dump_list_ready",
            5,
            message=session.messages[(55, 1)],
        )

    data = await FSMContext(storage, key).get_data()
    assert len(data["manual_list"]) == 1
    assert await FSMContext(storage, key).get_state() == (
        "CreateList:table_dump_ready"
    )


@pytest.mark.asyncio
async def test_concurrent_list_messages_serialize_fsm_mutations_via_outer_middleware(
    app_parts,
):
    dispatcher, bot, session, storage, registry, key = app_parts
    await _start_lists(app_parts)
    registry.events_started = 0
    registry.second_event_started.clear()
    session.block_method = EditMessageText

    first = asyncio.create_task(
        _feed_message(
            dispatcher,
            bot,
            _source_message(
                10,
                text="мирный житель",
                forward_origin=_origin("user", name="Alice"),
            ),
            10,
        )
    )
    await session.block_entered.wait()
    writes_after_first_entered = len(storage.mutation_keys)

    second = asyncio.create_task(
        _feed_message(
            dispatcher,
            bot,
            _source_message(
                11,
                text="мафия",
                forward_origin=_origin("user", name="Bob"),
            ),
            11,
        )
    )
    await registry.second_event_started.wait()
    assert len(storage.mutation_keys) == writes_after_first_entered

    session.block_release.set()
    await asyncio.gather(first, second)

    assert (await FSMContext(storage, key).get_data())["roles_dict"] == {
        "Alice": "мж",
        "Bob": "мафия",
    }
    assert registry.last_activity(key) is not None
    assert not registry.has_in_flight_event(key)
    assert set(storage.mutation_keys) == {key}
