from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


BACK_CALLBACK = "navigation_back"
BACK_TEXT = "🔙 Назад"
HOME_CALLBACK = "back_main_menu"
HOME_TEXT = "🏠 Главное меню"


def add_back_button(
    markup: InlineKeyboardMarkup | None,
    callback_data: str = BACK_CALLBACK,
) -> InlineKeyboardMarkup:
    rows = [list(row) for row in (markup.inline_keyboard if markup else ())]
    if not any(
        button.callback_data == callback_data
        for row in rows
        for button in row
    ):
        rows.append(
            [InlineKeyboardButton(text=BACK_TEXT, callback_data=callback_data)]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)
