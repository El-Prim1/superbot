from aiogram import Bot

from infrastructure.telegram.keyboards import convene_dm_keyboard


class TelegramNotifyAdapter:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send_dm(self, user_id: int, chat_id: int, text: str) -> object:
        return await self._bot.send_message(
            chat_id=user_id,
            text=text,
            reply_markup=convene_dm_keyboard(chat_id),
            disable_web_page_preview=True,
        )
