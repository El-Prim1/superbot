from collections.abc import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


MODE_NAMES = {
    "both": "Везде",
    "dm_only": "Только ЛС",
    "chat_only": "Только в чате",
}
CHATS_PER_PAGE = 5


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("📋 Мои чаты и режимы", "menu:chats")],
            [_button("😴 Глобальный мьют", "menu:mute")],
            [_button("⚙️ Настройки", "menu:settings")],
            [_button("❓ Помощь", "menu:help")],
        ]
    )


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[_button("⬅️ Назад в меню", "menu:back")]]
    )


def chats_menu_keyboard(
    user_chats: Sequence[dict],
    page: int = 0,
) -> InlineKeyboardMarkup:
    page_chats, page, total_pages = _paginate_chats(user_chats, page)
    rows: list[list[InlineKeyboardButton]] = []
    for chat in page_chats:
        suffix = f" — {MODE_NAMES.get(chat['mode'], 'Везде')}"
        title = str(chat["title"])[: max(1, 64 - len(suffix))]
        rows.append([_button(title + suffix, f"menu:chat:{chat['chat_id']}")])

    if total_pages > 1:
        navigation: list[InlineKeyboardButton] = []
        if page > 0:
            navigation.append(_button("⬅️ Назад", f"menu:page:{page - 1}"))
        if page < total_pages - 1:
            navigation.append(_button("Вперёд ➡️", f"menu:page:{page + 1}"))
        rows.append(navigation)

    rows.extend(
        [
            [_button("😴 Не звать меня 1 час", "menu:mute")],
            [_button("⚙️ Настройки", "menu:settings")],
            [_button("❓ Помощь", "menu:help")],
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def chat_detail_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    rows = [
        [_button("Везде", f"menu:mode:both:{chat_id}")],
        [_button("Только в личных сообщениях", f"menu:mode:dm_only:{chat_id}")],
        [_button("Только в чате", f"menu:mode:chat_only:{chat_id}")],
        [_button("Не звать здесь 1 час", f"menu:mute_chat:{chat_id}")],
        [_button("⬅️ Назад к списку чатов", "menu:chats")],
        [_button("⬅️ Назад в меню", "menu:back")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def global_mute_confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("Да, поставить паузу на 1 час", "menu:mute_yes")],
            [_button("Нет, назад", "menu:back")],
        ]
    )


def settings_placeholder_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("Мои чаты и режимы", "menu:chats")],
            [_button("⬅️ Назад в меню", "menu:back")],
        ]
    )


def convene_dm_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "🔕 Только в личных сообщениях",
                    f"mode:dm_only:{chat_id}",
                ),
                _button("💬 Только в чате", f"mode:chat_only:{chat_id}"),
            ],
            [_button("😴 Не звать 1 час", f"mute:1h:{chat_id}")],
        ]
    )


def settings_keyboard(
    user_chats: Sequence[dict],
    include_back: bool = False,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for chat in user_chats:
        chat_id = chat["chat_id"]
        rows.append(
            [
                _button("Везде", f"mode:both:{chat_id}"),
                _button("Только в личных сообщениях", f"mode:dm_only:{chat_id}"),
                _button("Только в чате", f"mode:chat_only:{chat_id}"),
            ]
        )
    rows.append([_button("😴 Не звать нигде 1 час", "global_mute")])
    if include_back:
        rows.append([_button("⬅️ Назад в меню", "menu:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _paginate_chats(
    chats: Sequence[dict],
    page: int,
) -> tuple[Sequence[dict], int, int]:
    total_pages = max(1, (len(chats) + CHATS_PER_PAGE - 1) // CHATS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * CHATS_PER_PAGE
    return chats[start : start + CHATS_PER_PAGE], page, total_pages


def _button(text: str, callback_data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=callback_data)
