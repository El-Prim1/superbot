import asyncio
from collections.abc import Awaitable, Callable

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter, TelegramServerError

from domain.group.convene import build_convene_text
from domain.group.models import ConveneUser


TELEGRAM_MESSAGE_MAX_LENGTH = 4096
MAX_TELEGRAM_CALLS_PER_CHUNK = 3
RETRY_BACKOFF_SECONDS = 1.0


class TelegramConveneAdapter:
    def __init__(
        self,
        bot: Bot,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._bot = bot
        self._sleep = sleep

    async def send_group_chunk(
        self,
        chat_id: int,
        reason: str | None,
        users: tuple[ConveneUser, ...],
        *,
        should_continue: Callable[[], Awaitable[bool]] | None = None,
    ) -> object:
        text = build_convene_text(reason, users)
        if not text:
            raise ValueError("Convene message cannot be empty")
        if len(text) > TELEGRAM_MESSAGE_MAX_LENGTH:
            raise ValueError(
                "Convene message exceeds Telegram's 4096-character limit"
            )

        return await self._send_text(
            chat_id,
            text,
            should_continue=should_continue,
        )

    async def send_group_notice(self, chat_id: int, text: str) -> object:
        if not text:
            raise ValueError("Convene notice cannot be empty")
        if len(text) > TELEGRAM_MESSAGE_MAX_LENGTH:
            raise ValueError("Convene notice exceeds Telegram's 4096-character limit")
        return await self._bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )

    async def _send_text(
        self,
        chat_id: int,
        text: str,
        *,
        should_continue: Callable[[], Awaitable[bool]] | None = None,
    ) -> object:
        for attempt in range(MAX_TELEGRAM_CALLS_PER_CHUNK):
            if should_continue is not None and not await should_continue():
                return None
            try:
                return await self._bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
            except asyncio.CancelledError:
                raise
            except TelegramRetryAfter as exc:
                if attempt + 1 >= MAX_TELEGRAM_CALLS_PER_CHUNK:
                    raise
                await self._sleep(exc.retry_after)
            except (TelegramNetworkError, TelegramServerError):
                if attempt + 1 >= MAX_TELEGRAM_CALLS_PER_CHUNK:
                    raise
                await self._sleep(RETRY_BACKOFF_SECONDS * (2**attempt))

        raise AssertionError("unreachable retry loop completion")
