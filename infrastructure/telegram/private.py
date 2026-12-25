from aiogram import Bot
from aiogram.exceptions import TelegramAPIError


class TelegramPrivateReadAdapter:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def get_chat_title(self, chat_id: int) -> str:
        try:
            chat = await self._bot.get_chat(chat_id)
        except TelegramAPIError:
            return "Чат не доступен"
        return chat.title or "Чат не доступен"

    async def get_member_status(self, chat_id: int, user_id: int) -> str | None:
        try:
            member = await self._bot.get_chat_member(chat_id, user_id)
        except TelegramAPIError:
            return None
        return member.status
