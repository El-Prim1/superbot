from collections.abc import Mapping, Sequence

from aiogram import types
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from domain.mafia.lists import TRUE_MAFIA_ROLES
from domain.mafia.reveal import ROLE_NAMES
from handlers.mafia.ui.navigation import (
    BACK_CALLBACK,
    BACK_TEXT,
    HOME_CALLBACK,
    HOME_TEXT,
)


def make_reply_buttons(
    buttons: Sequence[str],
    sizes: tuple[int, ...] = (2,),
    placeholder: str | None = None,
    resize_keyboard: bool = True,
) -> types.ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    for button_text in buttons:
        builder.button(text=button_text)
    builder.adjust(*sizes)
    return builder.as_markup(
        resize_keyboard=resize_keyboard,
        placeholder=placeholder,
    )


def make_inline_buttons(
    buttons: Mapping[str, str],
    sizes: tuple[int, ...] = (2,),
) -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for button_text, callback_data in buttons.items():
        builder.button(text=button_text, callback_data=callback_data)
    builder.adjust(*sizes)
    return builder.as_markup()


def get_reveal_role_keyboard() -> types.InlineKeyboardMarkup:
    return make_inline_buttons(
        {
            ROLE_NAMES["sherif"]: "role:sherif",
            ROLE_NAMES["doctor"]: "role:doctor",
            ROLE_NAMES["homeless"]: "role:homeless",
            ROLE_NAMES["mistress"]: "role:mistress",
            BACK_TEXT: BACK_CALLBACK,
        },
        sizes=(2, 2, 1),
    )


def get_number_keyboard(
    players_map: Mapping[int, str] | None = None,
) -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    players = players_map or {}
    for number in range(1, 31):
        player_name = players.get(number)
        button_text = f"{number}. {player_name[:7]}" if player_name else str(number)
        builder.button(text=button_text, callback_data=f"num:{number}")
    builder.adjust(5, 5, 5, 5)
    return builder.as_markup()


def build_keyboard_for_true_mafia() -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for role in TRUE_MAFIA_ROLES:
        builder.button(text=role, callback_data=f"select_role:{role}")
    builder.adjust(5, 5, 3, 3, 2, 2, 1)
    return builder.as_markup()


def get_dump_menu_keyboard(
    players_map: Mapping[int, str],
) -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for number in range(1, 31):
        player_name = players_map.get(number)
        button_text = f"{number}. {player_name[:7]}" if player_name else str(number)
        builder.button(text=button_text, callback_data=f"num:{number}")
    builder.adjust(5, 5, 5, 5)

    actions = InlineKeyboardBuilder()
    actions.button(text="✅ Готово", callback_data="dump_list_ready")
    actions.button(text="🔄 Сбросить", callback_data="dump_list_reset")
    actions.button(text=BACK_TEXT, callback_data=BACK_CALLBACK)
    actions.adjust(2, 1)
    builder.attach(actions)
    return builder.as_markup()


def get_lists_collect_keyboard() -> types.InlineKeyboardMarkup:
    return make_inline_buttons(
        {
            "✅ Готово": "list_ready",
            BACK_TEXT: BACK_CALLBACK,
        },
        sizes=(1,),
    )


def get_advocate_start_keyboard() -> types.InlineKeyboardMarkup:
    return make_inline_buttons({BACK_TEXT: BACK_CALLBACK}, sizes=(1,))


def get_advocate_menu_kb() -> types.InlineKeyboardMarkup:
    return make_inline_buttons(
        {
            "🔄 Сбросить / Новая игра": "advocate_reset",
            BACK_TEXT: BACK_CALLBACK,
        },
        sizes=(1,),
    )


def get_advocate_reset_keyboard() -> types.InlineKeyboardMarkup:
    return make_inline_buttons({HOME_TEXT: HOME_CALLBACK}, sizes=(1,))


def get_copy_keyboard(text_to_copy: str) -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="📋 Скопировать текст",
        copy_text=types.CopyTextButton(text=text_to_copy),
    )
    builder.button(text=HOME_TEXT, callback_data=HOME_CALLBACK)
    builder.adjust(1)
    return builder.as_markup()


def get_template_selection_keyboard(
    index: int,
    text_to_copy: str,
) -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder.from_markup(get_copy_keyboard(text_to_copy))
    builder.button(
        text="✅ Оставить этот вариант",
        callback_data=f"select_tmpl:{index}",
    )
    builder.adjust(1)
    return builder.as_markup()
