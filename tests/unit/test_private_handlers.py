from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from handlers.private.handlers import handle_callback, handle_start
from services.user.settings import (
    UserSettingsService,
    build_chats_menu_text,
    build_main_menu_text,
    settings_display_text,
)


@dataclass
class FakeRepository:
    chats: list[dict] = field(default_factory=list)
    registered: list[int] = field(default_factory=list)
    removed: list[tuple[int, int]] = field(default_factory=list)
    modes: list[tuple[int, int, str]] = field(default_factory=list)

    async def add_dm_user(self, user_id):
        self.registered.append(user_id)

    async def get_user_chats(self, user_id):
        return self.chats

    async def remove_user(self, chat_id, user_id):
        self.removed.append((chat_id, user_id))

    async def set_user_mode(self, chat_id, user_id, mode):
        self.modes.append((chat_id, user_id, mode))


@dataclass
class FakeTelegramRead:
    statuses: dict[tuple[int, int], str | None] = field(default_factory=dict)

    async def get_chat_title(self, chat_id):
        return f"Chat {chat_id}"

    async def get_member_status(self, chat_id, user_id):
        return self.statuses.get((chat_id, user_id), "member")


@dataclass
class FakeMute:
    per_chat: list[tuple[int, int]] = field(default_factory=list)
    global_users: list[int] = field(default_factory=list)

    async def set_per_chat_mute(self, chat_id, user_id):
        self.per_chat.append((chat_id, user_id))
        return 4600

    async def set_global_mute(self, user_id):
        self.global_users.append(user_id)
        return 4600


def service(repository=None, telegram=None, mute=None):
    return UserSettingsService(
        repository or FakeRepository(),
        telegram or FakeTelegramRead(),
        mute or FakeMute(),
    )


def private_message():
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=42, username="alice", first_name="Alice"),
        chat=SimpleNamespace(type="private"),
        answers=[],
    )

    async def answer(text, **kwargs):
        message.answers.append((text, kwargs))

    message.answer = answer
    return message


@pytest.mark.asyncio
async def test_start_registers_dm_allowlist_and_sends_original_menu():
    repository = FakeRepository()
    message = private_message()

    await handle_start(message, service(repository=repository))

    assert repository.registered == [42]
    assert message.answers[0][0] == build_main_menu_text()
    assert message.answers[0][1]["reply_markup"] is not None


@pytest.mark.asyncio
async def test_user_settings_load_titles_and_remove_departed_chats():
    repository = FakeRepository(
        chats=[
            {"chat_id": 100, "mode": "both", "muted_until": 0},
            {"chat_id": 200, "mode": "dm_only", "muted_until": 0},
        ]
    )
    telegram = FakeTelegramRead(statuses={(100, 42): "left"})
    settings = service(repository=repository, telegram=telegram)

    chats = await settings.get_user_chats(42)
    await settings.remove_departed_chats(42)

    assert [chat["title"] for chat in chats] == ["Chat 100", "Chat 200"]
    assert repository.removed == [(100, 42)]


@pytest.mark.asyncio
async def test_mode_callback_updates_existing_chat_and_rejects_unknown_mode():
    repository = FakeRepository(
        chats=[{"chat_id": 100, "mode": "both", "muted_until": 0}]
    )
    settings = service(repository=repository)
    message = SimpleNamespace(
        chat=SimpleNamespace(type="private"),
        text="Chat 100: Везде",
        reply_markup=None,
        edits=[],
    )

    async def edit_text(text, **kwargs):
        message.edits.append((text, kwargs))

    message.edit_text = edit_text

    callback = SimpleNamespace(
        message=message,
        data="mode:dm_only:100",
        from_user=SimpleNamespace(id=42),
        answers=[],
    )

    async def answer(text="", **kwargs):
        callback.answers.append((text, kwargs))

    callback.answer = answer
    await handle_callback(callback, settings)

    assert repository.modes == [(100, 42, "dm_only")]
    assert callback.answers[0][0] == "Установлен новый режим."
    assert "Только ЛС" in message.edits[0][0]

    invalid = SimpleNamespace(
        message=message,
        data="mode:unknown:100",
        from_user=SimpleNamespace(id=42),
        answers=[],
    )

    async def invalid_answer(text="", **kwargs):
        invalid.answers.append((text, kwargs))

    invalid.answer = invalid_answer
    await handle_callback(invalid, settings)
    assert invalid.answers[0][0] == "Чат или режим не найден"


def test_private_texts_preserve_source_content():
    assert build_chats_menu_text([]) == "У тебя пока нет чатов."
    assert build_chats_menu_text([{"chat_id": 1, "title": "A", "mode": "both"}]) == (
        "Выбери чат, чтобы настроить его:"
    )
    assert settings_display_text(
        [{"chat_id": 1, "title": "<A>", "mode": "both"}]
    ) == "Твои настройки:\n<blockquote>• &lt;A&gt; — Везде</blockquote>"
