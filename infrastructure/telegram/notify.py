from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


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


def convene_dm_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔕 Только в личных сообщениях",
                    callback_data=f"mode:dm_only:{chat_id}",
                ),
                InlineKeyboardButton(
                    text="💬 Только в чате",
                    callback_data=f"mode:chat_only:{chat_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="😴 Не звать 1 час",
                    callback_data=f"mute:1h:{chat_id}",
                ),
            ],
        ]
    )
