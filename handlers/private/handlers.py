import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, CallbackQuery, Message

from infrastructure.telegram.keyboards import (
    back_to_menu_keyboard,
    chat_detail_keyboard,
    chats_menu_keyboard,
    global_mute_confirmation_keyboard,
    main_menu_keyboard,
    settings_placeholder_keyboard,
)
from services.user.settings import (
    GLOBAL_MUTE_CONFIRMATION_TEXT,
    HELP_CONTACT_TEXT,
    MODE_NAMES,
    PRIVATE_COMMANDS_TEXT,
    SETTINGS_TEXT,
    UserSettingsService,
    build_chats_menu_text,
    build_main_menu_text,
    chat_settings_text,
)


logger = logging.getLogger(__name__)


async def handle_start(message: Message, settings: UserSettingsService) -> None:
    await settings.register_dm_user(message.from_user.id)
    await message.answer(build_main_menu_text(), reply_markup=main_menu_keyboard())


async def handle_menu(message: Message, settings: UserSettingsService) -> None:
    user_id = message.from_user.id
    await settings.remove_departed_chats(user_id)
    chats = await settings.get_user_chats(user_id)
    await message.answer(
        build_chats_menu_text(chats),
        reply_markup=chats_menu_keyboard(chats),
        disable_web_page_preview=True,
    )


async def handle_settings(message: Message) -> None:
    await message.answer(SETTINGS_TEXT, reply_markup=settings_placeholder_keyboard())


async def handle_global_mute(message: Message, settings: UserSettingsService) -> None:
    await settings.set_global_mute(message.from_user.id)
    await message.answer(GLOBAL_MUTE_CONFIRMATION_TEXT)


async def handle_commands(message: Message) -> None:
    await message.answer(PRIVATE_COMMANDS_TEXT)


async def handle_callback(
    callback: CallbackQuery,
    settings: UserSettingsService,
) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Меню доступно только в личных сообщениях", show_alert=True)
        return
    data = callback.data or ""
    parts = data.split(":")
    user_id = callback.from_user.id
    message = callback.message

    if data.startswith("menu:"):
        await _handle_menu_callback(callback, settings, parts, user_id)
        return
    if data.startswith("mode:"):
        if len(parts) != 3 or not _valid_int(parts[2]):
            await callback.answer("Неверный режим или ID чата", show_alert=True)
            return
        mode, chat_id = parts[1], int(parts[2])
        if mode not in MODE_NAMES or not await settings.set_mode(user_id, chat_id, mode):
            await callback.answer("Чат или режим не найден", show_alert=True)
            return
        await callback.answer("Установлен новый режим.")
        await message.edit_text(
            f"{message.text or ''}\n\nТекущий режим для чата: {MODE_NAMES[mode]}.",
            reply_markup=message.reply_markup,
            disable_web_page_preview=True,
        )
        return
    if data.startswith("mute:"):
        if len(parts) != 3 or not _valid_int(parts[2]):
            await callback.answer("Неверный ID чата", show_alert=True)
            return
        await settings.set_per_chat_mute(user_id, int(parts[2]))
        await callback.answer("Не буду звать тебя 1 час")
        await message.edit_text(
            f"{message.text or ''}\nВ этом чате ты отключен на 1 час.",
            reply_markup=message.reply_markup,
            disable_web_page_preview=True,
        )
        return
    await callback.answer("Неизвестное действие", show_alert=True)


async def _handle_menu_callback(
    callback: CallbackQuery,
    settings: UserSettingsService,
    parts: list[str],
    user_id: int,
) -> None:
    action = parts[1] if len(parts) > 1 else ""
    message = callback.message
    if action == "back":
        await callback.answer()
        await message.edit_text(build_main_menu_text(), reply_markup=main_menu_keyboard())
    elif action in {"chats", "page"}:
        page = int(parts[2]) if action == "page" and len(parts) == 3 and _valid_int(parts[2]) else 0
        chats = await settings.get_user_chats(user_id)
        await callback.answer()
        await message.edit_text(
            build_chats_menu_text(chats, page),
            reply_markup=chats_menu_keyboard(chats, page),
            disable_web_page_preview=True,
        )
    elif action == "chat" and len(parts) == 3 and _valid_int(parts[2]):
        chat_id = int(parts[2])
        chats = await settings.get_user_chats(user_id)
        chat = next((item for item in chats if int(item["chat_id"]) == chat_id), None)
        if chat is None:
            await callback.answer("Чат не найден.")
            await message.edit_text(
                build_chats_menu_text(chats), reply_markup=chats_menu_keyboard(chats)
            )
            return
        await callback.answer()
        await message.edit_text(
            chat_settings_text(chat), reply_markup=chat_detail_keyboard(chat_id)
        )
    elif action == "mode" and len(parts) == 4 and _valid_int(parts[3]):
        mode, chat_id = parts[2], int(parts[3])
        if mode not in MODE_NAMES or not await settings.set_mode(user_id, chat_id, mode):
            await callback.answer("Чат или режим не найден", show_alert=True)
            return
        chats = await settings.get_user_chats(user_id)
        chat = next(item for item in chats if int(item["chat_id"]) == chat_id)
        await callback.answer("Установлен новый режим.")
        await message.edit_text(chat_settings_text(chat), reply_markup=chat_detail_keyboard(chat_id))
    elif action == "mute_chat" and len(parts) == 3 and _valid_int(parts[2]):
        chat_id = int(parts[2])
        chats = await settings.get_user_chats(user_id)
        chat = next((item for item in chats if int(item["chat_id"]) == chat_id), None)
        if chat is None:
            await callback.answer("Чат не найден", show_alert=True)
            return
        await settings.set_per_chat_mute(user_id, chat_id)
        await callback.answer("Не буду звать тебя здесь 1 час")
        await message.edit_text(
            chat_settings_text(chat, "Не звать здесь 1 час."),
            reply_markup=chat_detail_keyboard(chat_id),
        )
    elif action == "mute":
        await callback.answer()
        await message.edit_text(
            "Сделать паузу на 1 час повсюду?",
            reply_markup=global_mute_confirmation_keyboard(),
        )
    elif action == "mute_yes":
        await settings.set_global_mute(user_id)
        await callback.answer("Глобальный мьют включён на 1 час")
        await message.edit_text(
            "Глобальный мьют включён.", reply_markup=back_to_menu_keyboard()
        )
    elif action == "settings":
        await callback.answer()
        await message.edit_text(SETTINGS_TEXT, reply_markup=settings_placeholder_keyboard())
    elif action == "help":
        await callback.answer()
        await message.edit_text(HELP_CONTACT_TEXT, reply_markup=back_to_menu_keyboard())
    else:
        await callback.answer("Неизвестное действие", show_alert=True)


def _valid_int(value: str) -> bool:
    try:
        int(value)
    except ValueError:
        return False
    return True


def create_private_router(settings: UserSettingsService) -> Router:
    router = Router(name="private")

    @router.message(F.chat.type == "private", Command("start"))
    async def start(message: Message) -> None:
        await handle_start(message, settings)

    @router.message(F.chat.type == "private", Command("menu"))
    async def menu(message: Message) -> None:
        await handle_menu(message, settings)

    @router.message(F.chat.type == "private", Command("zovsettings"))
    async def user_settings(message: Message) -> None:
        await handle_settings(message)

    @router.message(F.chat.type == "private", Command("unzov_all"))
    async def global_mute(message: Message) -> None:
        await handle_global_mute(message, settings)

    @router.message(F.chat.type == "private", Command("zovcommands"))
    async def commands(message: Message) -> None:
        await handle_commands(message)

    @router.callback_query(F.message.chat.type == "private")
    async def callback(callback: CallbackQuery) -> None:
        await handle_callback(callback, settings)

    return router
