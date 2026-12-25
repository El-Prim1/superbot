import asyncio
from dataclasses import dataclass, field

import pytest
from aiogram.exceptions import TelegramForbiddenError

from infrastructure.telegram.notify import TelegramNotifyAdapter, convene_dm_keyboard
from services.notify.service import (
    DM_DELAY_MAX_SECONDS,
    DM_DELAY_MIN_SECONDS,
    NotifyService,
    build_dm_text,
)


@dataclass
class FakeAllowlist:
    user_ids: list[int]

    async def get_dm_user_ids(self):
        return self.user_ids


@dataclass
class FakeTelegram:
    calls: list[tuple[int, int, str]] = field(default_factory=list)
    errors: dict[int, Exception] = field(default_factory=dict)

    async def send_dm(self, user_id, chat_id, text):
        self.calls.append((user_id, chat_id, text))
        error = self.errors.get(user_id)
        if error is not None:
            raise error
        return "sent"


@pytest.mark.asyncio
async def test_notify_sends_allowed_users_in_order_with_original_text_and_delay():
    allowlist = FakeAllowlist([3, 1])
    telegram = FakeTelegram()
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    service = NotifyService(
        allowlist,
        telegram,
        sleep=sleep,
        delay=lambda: 0.5,
    )

    result = await service.send_dm(100, "Mafia", "Срочно", [1, 2, 3])

    assert result.sent_user_ids == (1, 3)
    assert result.skipped_user_ids == (2,)
    assert result.failures == ()
    assert [call[0] for call in telegram.calls] == [1, 3]
    assert [call[1] for call in telegram.calls] == [100, 100]
    assert [call[2] for call in telegram.calls] == [
        "Тебя зовут в чате «Mafia»:\nПричина: Срочно",
        "Тебя зовут в чате «Mafia»:\nПричина: Срочно",
    ]
    assert sleeps == [0.5, 0.5]


def test_build_dm_text_preserves_zovbot_texts():
    assert build_dm_text("Mafia", None) == "Тебя зовут в чате «Mafia»"
    assert build_dm_text("Mafia", "Причина") == (
        "Тебя зовут в чате «Mafia»:\nПричина: Причина"
    )


@pytest.mark.asyncio
async def test_notify_does_not_send_outside_allowlist():
    telegram = FakeTelegram()
    service = NotifyService(
        FakeAllowlist([]),
        telegram,
        sleep=lambda seconds: asyncio.sleep(0),
    )

    result = await service.send_dm(100, "Mafia", None, [1, 2])

    assert result.sent_user_ids == ()
    assert result.skipped_user_ids == (1, 2)
    assert telegram.calls == []


@pytest.mark.asyncio
async def test_notify_continues_after_one_recipient_error_and_keeps_original_error():
    error = TelegramForbiddenError(None, "forbidden")
    telegram = FakeTelegram(errors={1: error})
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    service = NotifyService(
        FakeAllowlist([1, 2]), telegram, sleep=sleep, delay=lambda: 0.3
    )

    result = await service.send_dm(100, "Mafia", None, [1, 2])

    assert result.sent_user_ids == (2,)
    assert len(result.failures) == 1
    assert result.failures[0].user_id == 1
    assert result.failures[0].error is error
    assert [call[0] for call in telegram.calls] == [1, 2]
    assert sleeps == [0.3, 0.3]


@pytest.mark.asyncio
async def test_notify_uses_only_configured_delay_range_by_default():
    delays = []
    telegram = FakeTelegram()

    async def sleep(seconds):
        delays.append(seconds)

    service = NotifyService(FakeAllowlist([1]), telegram, sleep=sleep)
    await service.send_dm(100, "Mafia", None, [1])

    assert len(delays) == 1
    assert DM_DELAY_MIN_SECONDS <= delays[0] <= DM_DELAY_MAX_SECONDS


@pytest.mark.asyncio
async def test_notify_does_not_suppress_cancellation():
    class CancellingTelegram:
        async def send_dm(self, user_id, chat_id, text):
            raise asyncio.CancelledError

    service = NotifyService(FakeAllowlist([1]), CancellingTelegram())

    with pytest.raises(asyncio.CancelledError):
        await service.send_dm(100, "Mafia", None, [1])


def test_convene_dm_keyboard_preserves_callback_data_and_layout():
    keyboard = convene_dm_keyboard(123)

    assert [
        [button.callback_data for button in row]
        for row in keyboard.inline_keyboard
    ] == [
        ["mode:dm_only:123", "mode:chat_only:123"],
        ["mute:1h:123"],
    ]
    assert [
        [button.text for button in row] for row in keyboard.inline_keyboard
    ] == [
        ["🔕 Только в личных сообщениях", "💬 Только в чате"],
        ["😴 Не звать 1 час"],
    ]


@pytest.mark.asyncio
async def test_telegram_notify_adapter_sends_keyboard_and_private_chat_id():
    class FakeBot:
        def __init__(self):
            self.calls = []

        async def send_message(self, **kwargs):
            self.calls.append(kwargs)
            return "message"

    bot = FakeBot()
    result = await TelegramNotifyAdapter(bot).send_dm(42, 123, "text")

    assert result == "message"
    assert bot.calls[0]["chat_id"] == 42
    assert bot.calls[0]["text"] == "text"
    assert bot.calls[0]["disable_web_page_preview"] is True
    assert [
        [button.callback_data for button in row]
        for row in bot.calls[0]["reply_markup"].inline_keyboard
    ] == [["mode:dm_only:123", "mode:chat_only:123"], ["mute:1h:123"]]
