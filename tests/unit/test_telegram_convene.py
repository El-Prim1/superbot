import asyncio
from dataclasses import dataclass

import pytest
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramServerError,
)

from domain.group.models import ConveneUser
from infrastructure.telegram.convene import (
    TELEGRAM_MESSAGE_MAX_LENGTH,
    TelegramConveneAdapter,
)


@dataclass
class FakeBot:
    calls: list[dict]
    error: BaseException | None = None
    outcomes: list[object] | None = None

    async def send_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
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
    error = TelegramForbiddenError(None, "forbidden")
    bot = FakeBot(calls=[], error=error)
    sleeps = []
    adapter = TelegramConveneAdapter(bot, sleep=lambda delay: sleeps.append(delay))

    with pytest.raises(TelegramForbiddenError) as caught:
        await adapter.send_group_chunk(123, None, (participant(1),))

    assert caught.value is error
    assert bot.calls and len(bot.calls) == 1
    assert sleeps == []


@pytest.mark.asyncio
async def test_retry_after_retries_once_using_exact_retry_after():
    error = TelegramRetryAfter(None, "retry later", 17)
    bot = FakeBot(calls=[], outcomes=[error, "sent"])
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    result = await TelegramConveneAdapter(bot, sleep=fake_sleep).send_group_chunk(
        123, None, (participant(1),)
    )

    assert result == "sent"
    assert len(bot.calls) == 2
    assert sleeps == [17]


@pytest.mark.asyncio
async def test_retry_after_stops_at_three_api_calls_and_raises_original_error():
    errors = [
        TelegramRetryAfter(None, "retry 1", 11),
        TelegramRetryAfter(None, "retry 2", 22),
        TelegramRetryAfter(None, "retry 3", 33),
    ]
    bot = FakeBot(calls=[], outcomes=list(errors))
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    with pytest.raises(TelegramRetryAfter) as caught:
        await TelegramConveneAdapter(bot, sleep=fake_sleep).send_group_chunk(
            123, None, (participant(1),)
        )

    assert caught.value is errors[-1]
    assert len(bot.calls) == 3
    assert sleeps == [11, 22]


@pytest.mark.asyncio
@pytest.mark.parametrize("temporary_error", [TelegramNetworkError, TelegramServerError])
async def test_network_and_server_errors_retry_with_limited_backoff(temporary_error):
    bot = FakeBot(
        calls=[],
        outcomes=[temporary_error(None, "temporary"), "sent"],
    )
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    result = await TelegramConveneAdapter(bot, sleep=fake_sleep).send_group_chunk(
        123, None, (participant(1),)
    )

    assert result == "sent"
    assert len(bot.calls) == 2
    assert sleeps == [1.0]


@pytest.mark.asyncio
async def test_temporary_errors_share_the_three_call_limit():
    errors = [
        TelegramNetworkError(None, "network"),
        TelegramServerError(None, "server"),
        TelegramNetworkError(None, "network again"),
    ]
    bot = FakeBot(calls=[], outcomes=list(errors))
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    with pytest.raises(TelegramNetworkError) as caught:
        await TelegramConveneAdapter(bot, sleep=fake_sleep).send_group_chunk(
            123, None, (participant(1),)
        )

    assert caught.value is errors[-1]
    assert len(bot.calls) == 3
    assert sleeps == [1.0, 2.0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "permanent_error",
    [
        TelegramForbiddenError(None, "forbidden"),
        TelegramNotFound(None, "not found"),
        TelegramBadRequest(None, "bad request"),
    ],
)
async def test_permanent_errors_are_not_retried(permanent_error):
    bot = FakeBot(calls=[], error=permanent_error)
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    with pytest.raises(type(permanent_error)) as caught:
        await TelegramConveneAdapter(bot, sleep=fake_sleep).send_group_chunk(
            123, None, (participant(1),)
        )

    assert caught.value is permanent_error
    assert len(bot.calls) == 1
    assert sleeps == []


@pytest.mark.asyncio
async def test_cancellation_during_backoff_stops_without_another_api_call():
    bot = FakeBot(
        calls=[],
        outcomes=[TelegramNetworkError(None, "temporary"), "unexpected"],
    )

    async def cancelled_sleep(delay):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await TelegramConveneAdapter(bot, sleep=cancelled_sleep).send_group_chunk(
            123, None, (participant(1),)
        )

    assert len(bot.calls) == 1


@pytest.mark.asyncio
async def test_adapter_does_not_suppress_cancellation():
    class CancellingBot:
        async def send_message(self, **kwargs):
            raise asyncio.CancelledError

    adapter = TelegramConveneAdapter(CancellingBot())

    with pytest.raises(asyncio.CancelledError):
        await adapter.send_group_chunk(123, None, (participant(1),))
