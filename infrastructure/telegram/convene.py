from aiogram import Bot
from aiogram.enums import ParseMode

from domain.group.convene import build_convene_text
from domain.group.models import ConveneUser


TELEGRAM_MESSAGE_MAX_LENGTH = 4096


class TelegramConveneAdapter:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send_group_chunk(
        self,
        chat_id: int,
        reason: str | None,
        users: tuple[ConveneUser, ...],
    ) -> object:
        text = build_convene_text(reason, users)
        if not text:
            raise ValueError("Convene message cannot be empty")
        if len(text) > TELEGRAM_MESSAGE_MAX_LENGTH:
            raise ValueError(
                "Convene message exceeds Telegram's 4096-character limit"
            )

        return await self._bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
