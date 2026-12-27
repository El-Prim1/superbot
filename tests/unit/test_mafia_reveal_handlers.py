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
    EditMessageReplyMarkup,
    EditMessageText,
    SendMessage,
)

from handlers.mafia.middleware import MafiaFsmMiddleware
from handlers.mafia.reveal import create_reveal_router
from handlers.mafia.screens import (
    CURRENT_SCREEN_KEY,
    HISTORY_KEY,
    MAIN_MESSAGE_ID_KEY,
)
from handlers.mafia.ui import texts
from handlers.mafia.ui.navigation import BACK_CALLBACK
from infrastructure.mafia.fsm_activity import MafiaSessionActivityRegistry


@pytest.fixture(scope="module")
def contract() -> dict[str, Any]:
    path = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "mafia_behavior_contract.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))["reveal"]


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
        if isinstance(method, EditMessageReplyMarkup):
            key = (int(method.chat_id), method.message_id)
            message = self.messages[key].model_copy(
                update={"reply_markup": method.reply_markup}
            )
            self.messages[key] = message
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
    router = create_reveal_router()
    router.message.outer_middleware(MafiaFsmMiddleware(registry))
    router.callback_query.outer_middleware(MafiaFsmMiddleware(registry))
    dispatcher.include_router(router)

    key = StorageKey(bot_id=bot.id, chat_id=55, user_id=55)
    await FSMContext(storage, key).update_data(main_message_id=1)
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


async def _start_reveal(app_parts):
    dispatcher, bot, session, storage, registry, key = app_parts
    start_message = session.messages[(55, 1)]
    await _feed_callback(
        dispatcher,
        bot,
        "dummy_reveal",
        1,
        message=start_message,
    )
    return session.messages[(55, 1)]


async def _select_role(app_parts, role_key: str, update_id: int = 2):
    dispatcher, bot, session, storage, registry, key = app_parts
    screen = await _start_reveal(app_parts)
    await _feed_callback(
        dispatcher,
        bot,
        f"role:{role_key}",
        update_id,
        message=screen,
    )
    return session.messages[(55, 1)]


async def _load_dump(app_parts, text: str, update_id: int = 3):
    dispatcher, bot, session, storage, registry, key = app_parts
    await _feed_message(
        dispatcher,
        bot,
        _source_message(update_id, text=text),
        update_id,
    )
    return session.messages[(55, 1)]


def _answer_methods(session: LocalTelegramSession) -> list[AnswerCallbackQuery]:
    return [
        method
        for method in session.calls
        if isinstance(method, AnswerCallbackQuery)
    ]


def _inline_rows(markup: types.InlineKeyboardMarkup):
    return [
        [(button.text, button.callback_data) for button in row]
        for row in markup.inline_keyboard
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
async def test_start_and_role_screens_match_contract_and_fsm_data(app_parts, contract):
    dispatcher, bot, session, storage, registry, key = app_parts
    screen = await _start_reveal(app_parts)

    assert screen.text == contract["golden_texts"]["start"]
    assert _inline_rows(screen.reply_markup) == [
        [(text, callback_data) for text, callback_data in row]
        for row in contract["role_selection_screen"]["rows"]
    ]
    assert await FSMContext(storage, key).get_state() is None
    assert (await FSMContext(storage, key).get_data())[MAIN_MESSAGE_ID_KEY] == 1
    assert _answer_methods(session)[0].callback_query_id == "callback-1"

    await _feed_callback(dispatcher, bot, "role:homeless", 2, message=screen)
    screen = session.messages[(55, 1)]
    state = FSMContext(storage, key)
    data = await state.get_data()

    assert await state.get_state() == "RevealState:waiting_for_number_or_forward"
    assert data["selected_role"] == "homeless"
    assert data["table_players"] == {}
    assert data["homeless_first_target"] is None
    assert data["sheriff_messages"] == []
    assert screen.text == contract["golden_texts"]["role_selection"].format(
        role_title=contract["role_names"]["homeless"],
        extra_text="к которому придешь\n",
    )
    assert _inline_rows(screen.reply_markup) == [[("🔙 Назад", BACK_CALLBACK)]]
    assert len((await state.get_data())[HISTORY_KEY]) <= 30
    assert (await state.get_data())[CURRENT_SCREEN_KEY]["text"] == screen.text
    assert registry.last_activity(key) is not None
    assert storage.mutation_keys
    assert set(storage.mutation_keys) == {key}


@pytest.mark.parametrize(
    ("role_key", "extra_text"),
    [
        ("sherif", "\n"),
        ("doctor", "\n"),
        ("homeless", "к которому придешь\n"),
        ("mistress", "\n"),
    ],
)
@pytest.mark.asyncio
async def test_each_role_selection_uses_contract_text(app_parts, contract, role_key, extra_text):
    screen = await _select_role(app_parts, role_key)

    assert screen.text == contract["golden_texts"]["role_selection"].format(
        role_title=contract["role_names"][role_key],
        extra_text=extra_text,
    )


@pytest.mark.asyncio
async def test_dump_inputs_follow_contract_and_empty_parse_is_invalid(app_parts, contract):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "doctor")

    for index, case in enumerate(contract["player_dump_cases"], start=10):
        current = session.messages[(55, 1)]
        await _feed_callback(
            dispatcher,
            bot,
            "role:doctor",
            index,
            message=current,
        )
        await _feed_message(
            dispatcher,
            bot,
            _source_message(index + 50, text=case["input"]),
            index + 50,
        )
        expected = {
            int(number): name
            for number, name in case["handler_parser_expected"].items()
        }
        data = await FSMContext(storage, key).get_data()
        screen = session.messages[(55, 1)]
        if expected:
            assert data["table_players"] == expected
            assert screen.text == contract["golden_texts"]["dump_loaded"].format(
                count=len(expected)
            )
        else:
            assert screen.text == contract["golden_texts"]["invalid_dump"]

    assert await FSMContext(storage, key).get_state() == (
        "RevealState:waiting_for_number_or_forward"
    )


@pytest.mark.asyncio
async def test_caption_dump_and_number_keyboard_match_contract(app_parts, contract):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "doctor")
    await _feed_message(
        dispatcher,
        bot,
        _source_message(3, caption="1. Алиса\n30. Zoe"),
        3,
    )
    screen = session.messages[(55, 1)]
    keyboard = screen.reply_markup

    assert screen.text == contract["golden_texts"]["dump_loaded"].format(count=2)
    number_rows = keyboard.inline_keyboard[:-1]
    assert len(number_rows) == contract["number_keyboard"]["rows"]
    assert [len(row) for row in number_rows] == (
        contract["number_keyboard"]["buttons_per_row"]
    )
    assert _inline_rows(
        types.InlineKeyboardMarkup(inline_keyboard=[keyboard.inline_keyboard[-1]])
    ) == [[("🔙 Назад", BACK_CALLBACK)]]
    buttons = [button for row in number_rows for button in row]
    assert len(buttons) == 30
    assert (buttons[0].text, buttons[0].callback_data) == (
        contract["number_keyboard"]["label_with_name"],
        "num:1",
    )
    assert (buttons[-1].text, buttons[-1].callback_data) == ("30. Zoe", "num:30")
    assert (await FSMContext(storage, key).get_data())["table_players"] == {
        1: "Алиса",
        30: "Zoe",
    }


@pytest.mark.parametrize(
    ("role_key", "expected_raw"),
    [
        ("doctor", "Кого будем лечить? \n\nТы выбрал Алиса"),
        ("mistress", "С кем будем спать? \n\nТы выбрал Алиса"),
    ],
)
@pytest.mark.asyncio
async def test_number_results_match_role_templates_and_copy_button(
    app_parts,
    role_key,
    expected_raw,
):
    dispatcher, bot, session, storage, _, _ = app_parts
    await _select_role(app_parts, role_key)
    screen = await _load_dump(app_parts, "1. Алиса")
    await _feed_callback(dispatcher, bot, "num:1", 4, message=screen)
    result = session.sent_messages[-1]

    assert result.text == f"{texts.REVEAL_NUMBER_RESULT_PREFIX}<code>{expected_raw}</code>"
    assert result.reply_markup.inline_keyboard[0][0].copy_text.text == expected_raw
    assert result.reply_markup.inline_keyboard[1][0].callback_data == "back_main_menu"


@pytest.mark.asyncio
@pytest.mark.parametrize("selected_index", [0, 1, 2])
async def test_sheriff_candidates_and_selection_match_contract(
    app_parts,
    contract,
    selected_index,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "sherif")
    screen = await _load_dump(app_parts, "1. Алиса")
    await _feed_callback(dispatcher, bot, "num:1", 4, message=screen)

    candidates = session.sent_messages
    expected = contract["template_outputs_for_target_Алиса"]["sherif"]
    assert [item.text for item in candidates] == [
        texts.REVEAL_TEMPLATE_CANDIDATE_TEXT.format(
            number=index + 1,
            result=template["html"],
        )
        for index, template in enumerate(expected)
    ]
    assert [
        item.reply_markup.inline_keyboard[2][0].callback_data
        for item in candidates
    ] == ["select_tmpl:0", "select_tmpl:1", "select_tmpl:2"]
    assert (await FSMContext(storage, key).get_data())["sheriff_messages"] == [
        item.message_id for item in candidates
    ]

    deleted_before = len(session.deleted_message_ids)
    selected = candidates[selected_index]
    await _feed_callback(
        dispatcher,
        bot,
        f"select_tmpl:{selected_index}",
        5,
        message=selected,
    )
    assert session.deleted_message_ids[deleted_before:] == [
        candidate.message_id
        for candidate in candidates
        if candidate.message_id != selected.message_id
    ]
    assert len(
        session.messages[(55, selected.message_id)].reply_markup.inline_keyboard
    ) == 2
    assert (await FSMContext(storage, key).get_data())["sheriff_messages"] == []
    assert _answer_methods(session)[-1].text == texts.REVEAL_TEMPLATE_SELECTED_ALERT


@pytest.mark.asyncio
async def test_sheriff_forwarded_sender_gets_three_contract_templates(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "sherif")
    await _feed_message(
        dispatcher,
        bot,
        _source_message(3, forward_origin=_origin("user", name="Алиса")),
        3,
    )

    candidates = session.sent_messages
    expected = contract["template_outputs_for_target_Алиса"]["sherif"]
    assert [message.text for message in candidates] == [
        texts.REVEAL_TEMPLATE_CANDIDATE_TEXT.format(
            number=index + 1,
            result=template["html"],
        )
        for index, template in enumerate(expected)
    ]
    assert (await FSMContext(storage, key).get_data())["sheriff_messages"] == [
        message.message_id for message in candidates
    ]


@pytest.mark.asyncio
async def test_sheriff_template_selection_continues_after_telegram_delete_error(app_parts):
    dispatcher, bot, session, storage, _, _ = app_parts
    await _select_role(app_parts, "sherif")
    screen = await _load_dump(app_parts, "1. Алиса")
    await _feed_callback(dispatcher, bot, "num:1", 4, message=screen)
    candidates = session.sent_messages
    session.failures.append(
        (DeleteMessage, TelegramAPIError, "not enough rights to delete")
    )

    await _feed_callback(
        dispatcher,
        bot,
        "select_tmpl:0",
        5,
        message=candidates[0],
    )

    assert len(
        session.messages[(55, candidates[0].message_id)].reply_markup.inline_keyboard
    ) == 2
    assert (await FSMContext(storage, _key(bot)).get_data())["sheriff_messages"] == []
    assert _answer_methods(session)[-1].text == texts.REVEAL_TEMPLATE_SELECTED_ALERT


def _key(bot: Bot) -> StorageKey:
    return StorageKey(bot_id=bot.id, chat_id=55, user_id=55)


@pytest.mark.asyncio
async def test_homeless_number_path_uses_two_targets_then_resets_first_target(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "homeless")
    screen = await _load_dump(app_parts, "1. Алиса\n2. Борис")
    await _feed_callback(dispatcher, bot, "num:1", 4, message=screen)
    first_target_screen = session.messages[(55, 1)]

    assert first_target_screen.text == contract["golden_texts"][
        "homeless_first_number"
    ].format(target="Алиса")
    assert (await FSMContext(storage, key).get_data())["homeless_first_target"] == (
        "Алиса"
    )

    await _feed_callback(dispatcher, bot, "num:2", 5, message=first_target_screen)
    result = session.sent_messages[-1]
    raw = contract["template_outputs_for_target_Алиса"]["homeless"]["raw"]
    assert result.text == f"{texts.REVEAL_NUMBER_RESULT_PREFIX}<code>{raw}</code>"
    assert result.reply_markup.inline_keyboard[0][0].copy_text.text == raw
    assert (await FSMContext(storage, key).get_data())["homeless_first_target"] is None


@pytest.mark.asyncio
async def test_forwarded_sender_origins_and_unavailable_names(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "doctor")

    cases = [
        (_origin("user", name="Алиса"), "Алиса", None),
        (_origin("hidden_user", name="Скрытый"), "Скрытый", None),
        (_origin("channel", name="Канал"), "Канал", None),
        (_origin("chat", name="Подпись"), "Подпись", None),
        (_origin("chat"), "Аноним", None),
        (_origin("user", is_bot=True, name="Бот"), None, texts.REVEAL_FORWARDED_BOT_NOTICE),
        (_origin("user"), None, texts.REVEAL_FORWARDED_NAME_UNKNOWN),
        (_origin("hidden_user"), None, texts.REVEAL_FORWARDED_NAME_UNKNOWN),
        (_origin("channel"), None, texts.REVEAL_FORWARDED_NAME_UNKNOWN),
    ]
    for index, (origin, target, notice) in enumerate(cases, start=10):
        await _feed_message(
            dispatcher,
            bot,
            _source_message(index, forward_origin=origin),
            index,
        )
        if notice:
            assert session.messages[(55, 1)].text == notice
        else:
            result = session.sent_messages[-1]
            assert result.text == (
                f"{texts.REVEAL_FORWARDED_RESULT_PREFIX}"
                f"<code>Кого будем лечить? \n\nТы выбрал {target}</code>"
            )
        await _feed_callback(
            dispatcher,
            bot,
            "role:doctor",
            index + 100,
            message=session.messages[(55, 1)],
        )

    assert await FSMContext(storage, key).get_state() == (
        "RevealState:waiting_for_number_or_forward"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "caption", "origin", "expected_fragment"),
    [
        (
            "обычный forwarded text",
            None,
            _origin("user", name="Текст"),
            "Ты выбрал Текст",
        ),
        (
            None,
            "подпись к forwarded media",
            _origin("user", name="Подпись"),
            "Ты выбрал Подпись",
        ),
        (
            None,
            None,
            _origin("hidden_user", name="Без текста"),
            "Ты выбрал Без текста",
        ),
    ],
)
async def test_forwarded_text_caption_and_empty_content_are_safe(
    app_parts,
    text,
    caption,
    origin,
    expected_fragment,
):
    dispatcher, bot, session, _, _, _ = app_parts
    await _select_role(app_parts, "doctor")
    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            3,
            text=text,
            caption=caption,
            forward_origin=origin,
        ),
        3,
    )

    assert expected_fragment in session.sent_messages[-1].text


@pytest.mark.asyncio
async def test_caption_only_forwarded_dump_is_parsed_before_origin(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "doctor")
    await _feed_message(
        dispatcher,
        bot,
        _source_message(
            3,
            caption="1. Алиса",
            forward_origin=_origin("user", name="Forwarder"),
        ),
        3,
    )

    assert session.messages[(55, 1)].text == texts.REVEAL_DUMP_LOADED_TEXT.format(
        count=1
    )
    assert (await FSMContext(storage, key).get_data())["table_players"] == {
        1: "Алиса"
    }


@pytest.mark.asyncio
async def test_html_targets_are_escaped_in_forward_result_and_homeless_prompt(app_parts):
    dispatcher, bot, session, storage, _, _ = app_parts
    await _select_role(app_parts, "doctor")
    await _feed_message(
        dispatcher,
        bot,
        _source_message(3, forward_origin=_origin("user", name="<Alice & Bob>")),
        3,
    )
    result = session.sent_messages[-1]

    assert result.text.endswith(
        "<code>Кого будем лечить? \n\nТы выбрал &lt;Alice &amp; Bob&gt;</code>"
    )
    assert (
        result.reply_markup.inline_keyboard[0][0].copy_text.text
        == "Кого будем лечить? \n\nТы выбрал <Alice & Bob>"
    )

    await _select_role(app_parts, "homeless", update_id=20)
    await _feed_message(
        dispatcher,
        bot,
        _source_message(21, forward_origin=_origin("user", name="<Alice & Bob>")),
        21,
    )
    assert "К кому пришел: <b>&lt;Alice &amp; Bob&gt;</b>" in (
        session.messages[(55, 1)].text
    )


@pytest.mark.asyncio
async def test_homeless_forwarded_path_uses_two_targets_then_resets_first_target(
    app_parts,
    contract,
):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "homeless")
    await _feed_message(
        dispatcher,
        bot,
        _source_message(3, forward_origin=_origin("user", name="Алиса")),
        3,
    )

    assert session.messages[(55, 1)].text == contract["golden_texts"][
        "homeless_first_forward"
    ].format(target="Алиса")
    assert (await FSMContext(storage, key).get_data())["homeless_first_target"] == (
        "Алиса"
    )

    await _feed_message(
        dispatcher,
        bot,
        _source_message(4, forward_origin=_origin("hidden_user", name="Борис")),
        4,
    )
    result = session.sent_messages[-1]
    raw = contract["template_outputs_for_target_Алиса"]["homeless"]["raw"]

    assert result.text == f"{texts.REVEAL_FORWARDED_RESULT_PREFIX}<code>{raw}</code>"
    assert result.reply_markup.inline_keyboard[0][0].copy_text.text == raw
    assert (await FSMContext(storage, key).get_data())["homeless_first_target"] is None


@pytest.mark.asyncio
async def test_empty_message_without_forward_is_ignored_without_exception(app_parts):
    dispatcher, bot, session, _, _, _ = app_parts
    await _select_role(app_parts, "doctor")
    delete_count = len(session.deleted_message_ids)

    await _feed_message(dispatcher, bot, _source_message(3), 3)

    assert len(session.deleted_message_ids) == delete_count + 1
    assert session.messages[(55, 1)].text == texts.REVEAL_ROLE_SELECTION_TEXT.format(
        role_title="👨🏼‍⚕️ Доктор",
        extra_text="\n",
    )


@pytest.mark.asyncio
async def test_missing_role_alert_and_callback_without_message(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    screen = await _start_reveal(app_parts)
    await _feed_callback(dispatcher, bot, "role:unknown", 2, message=screen)
    await _feed_callback(
        dispatcher,
        bot,
        "num:1",
        3,
        message=session.messages[(55, 1)],
    )

    assert _answer_methods(session)[-1].text == texts.REVEAL_MISSING_ROLE_ALERT
    assert session.messages[(55, 1)].text == texts.REVEAL_MISSING_ROLE
    assert await FSMContext(storage, key).get_state() is None

    await _feed_callback(dispatcher, bot, "dummy_reveal", 4, message=None)
    assert _answer_methods(session)[-1].text == texts.MESSAGE_ACCESS_ERROR_ALERT
    assert _answer_methods(session)[-1].show_alert is True


@pytest.mark.asyncio
async def test_screen_api_errors_follow_existing_fallback_behavior(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    session.failures.extend(
        [
            (
                EditMessageText,
                TelegramBadRequest,
                "message to edit not found",
            ),
            (SendMessage, TelegramAPIError, "temporary Telegram failure"),
        ]
    )

    await _feed_callback(
        dispatcher,
        bot,
        "dummy_reveal",
        1,
        message=session.messages[(55, 1)],
    )

    assert any(isinstance(call, SendMessage) for call in session.calls)
    assert _answer_methods(session)[-1].callback_query_id == "callback-1"
    assert (await FSMContext(storage, key).get_data())[MAIN_MESSAGE_ID_KEY] == 1


@pytest.mark.asyncio
async def test_input_delete_api_error_does_not_interrupt_reveal_handler(app_parts):
    dispatcher, bot, session, storage, _, key = app_parts
    await _select_role(app_parts, "doctor")
    session.failures.append(
        (DeleteMessage, TelegramAPIError, "not enough rights to delete")
    )

    await _feed_message(
        dispatcher,
        bot,
        _source_message(3, text="1. Алиса"),
        3,
    )

    assert session.messages[(55, 1)].text == texts.REVEAL_DUMP_LOADED_TEXT.format(
        count=1
    )
    assert (await FSMContext(storage, key).get_data())["table_players"] == {
        1: "Алиса"
    }


@pytest.mark.asyncio
async def test_two_updates_serialize_fsm_mutations_through_same_outer_middleware(
    app_parts,
):
    dispatcher, bot, session, storage, registry, key = app_parts
    await _select_role(app_parts, "doctor")
    registry.events_started = 0
    registry.second_event_started.clear()
    session.block_method = EditMessageText

    first = asyncio.create_task(
        _feed_message(
            dispatcher,
            bot,
            _source_message(10, text="1. Alice"),
            10,
        )
    )
    await session.block_entered.wait()
    mutations_after_first_entered = len(storage.mutation_keys)

    second = asyncio.create_task(
        _feed_message(
            dispatcher,
            bot,
            _source_message(11, text="1. Bob"),
            11,
        )
    )
    await registry.second_event_started.wait()
    assert len(storage.mutation_keys) == mutations_after_first_entered

    session.block_release.set()
    await asyncio.gather(first, second)

    assert (await FSMContext(storage, key).get_data())["table_players"] == {
        1: "Bob"
    }
    assert not registry.has_in_flight_event(key)
    assert registry.last_activity(key) is not None
