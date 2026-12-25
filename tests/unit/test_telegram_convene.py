import asyncio
from dataclasses import dataclass

import pytest
from aiogram.exceptions import TelegramRetryAfter

from domain.group.models import ConveneUser
from infrastructure.telegram.convene import (
    TELEGRAM_MESSAGE_MAX_LENGTH,
    TelegramConveneAdapter,
)


@dataclass
class FakeBot:
    calls: list[dict]
    error: BaseException | None = None

    async def send_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return "telegram-message"


def participant(
    user_id: int,
    *,
    username: str | None = None,
    first_name: str | None = "User",
) -> ConveneUser:
    return ConveneUser(
        user_id=user_id,
        username=username,
        first_name=first_name,
        mode="both",
        is_muted=False,
        dm_allowed=True,
    )


@pytest.mark.asyncio
async def test_adapter_sends_group_chunk_with_html_and_chat_id():
    bot = FakeBot(calls=[])
    adapter = TelegramConveneAdapter(bot)

    result = await adapter.send_group_chunk(
        123,
        "Reason <safe>",
        (participant(1, username="alice"), participant(2, first_name="Bob")),
    )

    assert result == "telegram-message"
    assert bot.calls == [
        {
            "chat_id": 123,
            "text": (
                "Reason &lt;safe&gt;\n"
                '@alice <a href="tg://user?id=2">Bob</a>'
            ),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ]


@pytest.mark.asyncio
async def test_adapter_preserves_user_order_and_domain_escaping():
    bot = FakeBot(calls=[])
    adapter = TelegramConveneAdapter(bot)

    await adapter.send_group_chunk(
        321,
        None,
        (
            participant(3, first_name="<Third>"),
            participant(1, username="first"),
            participant(2, first_name="Second & Co"),
        ),
    )

    assert bot.calls[0]["text"] == (
        '<a href="tg://user?id=3">&lt;Third&gt;</a> '
        '@first '
        '<a href="tg://user?id=2">Second &amp; Co</a>'
    )


@pytest.mark.asyncio
async def test_adapter_rejects_empty_content_without_calling_telegram():
    bot = FakeBot(calls=[])
    adapter = TelegramConveneAdapter(bot)

    with pytest.raises(ValueError, match="cannot be empty"):
        await adapter.send_group_chunk(123, None, ())

    assert bot.calls == []


@pytest.mark.asyncio
async def test_adapter_rejects_oversized_message_without_truncating_mentions():
    bot = FakeBot(calls=[])
    adapter = TelegramConveneAdapter(bot)
    long_reason = "x" * TELEGRAM_MESSAGE_MAX_LENGTH

    with pytest.raises(ValueError, match="4096"):
        await adapter.send_group_chunk(123, long_reason, (participant(1),))

    assert bot.calls == []


@pytest.mark.asyncio
async def test_adapter_passes_telegram_error_instance_and_attributes_unchanged():
    error = TelegramRetryAfter(None, "retry later", 17)
    bot = FakeBot(calls=[], error=error)
    adapter = TelegramConveneAdapter(bot)

    with pytest.raises(TelegramRetryAfter) as caught:
        await adapter.send_group_chunk(123, None, (participant(1),))

    assert caught.value is error
    assert caught.value.retry_after == 17


@pytest.mark.asyncio
async def test_adapter_does_not_suppress_cancellation():
    class CancellingBot:
        async def send_message(self, **kwargs):
            raise asyncio.CancelledError

    adapter = TelegramConveneAdapter(CancellingBot())

    with pytest.raises(asyncio.CancelledError):
        await adapter.send_group_chunk(123, None, (participant(1),))
