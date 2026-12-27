from functools import partial

from aiogram import F, Bot, Router, html, types
from aiogram.fsm.context import FSMContext

from domain.mafia.models import ForwardOrigin
from handlers.mafia.lists_states import (
    CreateList,
    NumberCallback,
    RoleSelectCallback,
)
from handlers.mafia.screens import send_or_edit_screen
from handlers.mafia.ui import texts
from handlers.mafia.ui.keyboards import (
    build_keyboard_for_true_mafia,
    get_copy_keyboard,
    get_dump_menu_keyboard,
    get_lists_collect_keyboard,
)
from services.mafia.lists import ListsService


def _as_forward_origin(
    origin: types.MessageOriginUser
    | types.MessageOriginHiddenUser
    | types.MessageOriginChannel
    | types.MessageOriginChat
    | None,
) -> ForwardOrigin | None:
    if isinstance(origin, types.MessageOriginUser):
        return ForwardOrigin(
            kind="user",
            sender_first_name=origin.sender_user.first_name,
            sender_is_bot=origin.sender_user.is_bot,
        )
    if isinstance(origin, types.MessageOriginHiddenUser):
        return ForwardOrigin(
            kind="hidden_user",
            hidden_sender_name=origin.sender_user_name,
        )
    if isinstance(origin, types.MessageOriginChannel):
        return ForwardOrigin(
            kind="channel",
            chat_title=origin.chat.title,
        )
    if isinstance(origin, types.MessageOriginChat):
        return ForwardOrigin(
            kind="chat",
            author_signature=origin.author_signature,
        )
    return None


async def start_make_list(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    if callback.message is None:
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    await state.set_state(CreateList.waiting_for_messages)
    await state.update_data(roles_dict={}, manual_list=[], table_players={})
    await send_or_edit_screen(
        bot=bot,
        chat_id=callback.message.chat.id,
        state=state,
        text=texts.LISTS_START_TEXT,
        reply_markup=get_lists_collect_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


async def forwarded_message_or_text(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
    service: ListsService,
) -> None:
    data = await state.get_data()
    result = service.process_input(
        text=message.text or message.caption,
        origin=_as_forward_origin(message.forward_origin),
        current_roles=data.get("roles_dict", {}),
    )

    if result.kind == "ignored":
        return
    if result.kind == "invalid_dump":
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_INVALID_DUMP_TEXT,
        )
        return
    if result.kind == "manual_dump":
        players = dict(result.players)
        await state.set_state(CreateList.table_dump_ready)
        await state.update_data(
            manual_list=[],
            table_players=players,
            selected_player_name=None,
        )
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.LISTS_DUMP_LOADED_TEXT.format(count=len(players)),
            reply_markup=get_dump_menu_keyboard(players),
            parse_mode="HTML",
        )
        return

    roles = result.roles_as_dict()
    if result.recognized_role is not None:
        await state.update_data(roles_dict=roles)
    await send_or_edit_screen(
        bot=bot,
        chat_id=message.chat.id,
        state=state,
        text=texts.LISTS_AUTOMATIC_PREVIEW_TEXT.format(
            count=len(roles),
            preview=result.preview or "",
        ),
        reply_markup=get_lists_collect_keyboard(),
        parse_mode="HTML",
    )


async def ready_button(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
    service: ListsService,
) -> None:
    data = await state.get_data()
    result = service.finish_automatic_list(data.get("roles_dict", {}))
    if result is None:
        await callback.answer(
            texts.LISTS_AUTOMATIC_EMPTY_ALERT,
            show_alert=True,
        )
        return

    message = callback.message
    if not isinstance(message, types.Message):
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    await message.answer(
        texts.LISTS_AUTOMATIC_RESULT_COUNT.format(count=result.count)
        + result.html,
        parse_mode="HTML",
        reply_markup=get_copy_keyboard(result.copy_text),
    )
    await state.update_data(roles_dict={})
    await send_or_edit_screen(
        bot=bot,
        chat_id=message.chat.id,
        state=state,
        text=texts.LISTS_AUTOMATIC_COLLECT_AGAIN_TEXT,
        reply_markup=get_lists_collect_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


async def process_number_click(
    callback: types.CallbackQuery,
    callback_data: NumberCallback,
    state: FSMContext,
    bot: Bot,
) -> None:
    message = callback.message
    if message is None:
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    data = await state.get_data()
    players = data.get("table_players", {})
    name = players.get(
        callback_data.number,
        f"игрок №{callback_data.number}",
    )
    await state.update_data(selected_player_name=name)
    await send_or_edit_screen(
        bot=bot,
        chat_id=message.chat.id,
        state=state,
        text=texts.LISTS_MANUAL_SELECTED_PLAYER_TEXT.format(
            name=html.quote(name),
        ),
        reply_markup=build_keyboard_for_true_mafia(),
        parse_mode="HTML",
    )
    await callback.answer()


async def role_click(
    callback: types.CallbackQuery,
    callback_data: RoleSelectCallback,
    state: FSMContext,
    bot: Bot,
    service: ListsService,
) -> None:
    data = await state.get_data()
    result = service.add_manual_role(
        data.get("manual_list", []),
        data.get("selected_player_name"),
        callback_data.role,
    )
    if result.status == "missing_player":
        await callback.answer(
            texts.LISTS_PLAYER_NUMBER_REQUIRED_ALERT,
            show_alert=True,
        )
        return

    await state.update_data(
        manual_list=list(result.items),
        selected_player_name=None,
    )
    message = callback.message
    if message is not None:
        players = data.get("table_players", {})
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.LISTS_MANUAL_ROLE_PREVIEW_TEXT.format(
                count=len(result.items),
                preview=result.preview or "",
            ),
            reply_markup=get_dump_menu_keyboard(players),
            parse_mode="HTML",
        )
    await callback.answer()


async def process_dump_ready(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
    service: ListsService,
) -> None:
    data = await state.get_data()
    result = service.finish_manual_list(data.get("manual_list", []))
    if result is None:
        await callback.answer(texts.LISTS_MANUAL_EMPTY_ALERT, show_alert=True)
        return

    message = callback.message
    if not isinstance(message, types.Message):
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    await message.answer(
        texts.LISTS_MANUAL_READY_PREFIX + result.html,
        reply_markup=get_copy_keyboard(result.copy_text),
        parse_mode="HTML",
    )
    await callback.answer()
    await state.update_data(manual_list=[], selected_player_name=None)
    await send_or_edit_screen(
        bot=bot,
        chat_id=message.chat.id,
        state=state,
        text=texts.LISTS_MANUAL_READY_COMPLETE,
        reply_markup=get_dump_menu_keyboard(data.get("table_players", {})),
        parse_mode="HTML",
    )


async def process_dump_reset(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    message = callback.message
    if message is None:
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    await state.update_data(manual_list=[], selected_player_name=None)
    players = (await state.get_data()).get("table_players", {})
    await send_or_edit_screen(
        bot=bot,
        chat_id=message.chat.id,
        state=state,
        text=texts.LISTS_MANUAL_RESET_TEXT,
        reply_markup=get_dump_menu_keyboard(players),
        parse_mode="HTML",
    )
    await callback.answer(texts.LISTS_MANUAL_RESET_CALLBACK_ANSWER)


def create_lists_router(service: ListsService | None = None) -> Router:
    lists_service = service or ListsService()
    router = Router(name="mafia-lists")
    router.callback_query.register(
        start_make_list,
        F.data == "make_list",
    )
    router.message.register(
        partial(forwarded_message_or_text, service=lists_service),
        CreateList.waiting_for_messages,
        F.text | F.caption,
    )
    router.callback_query.register(
        partial(ready_button, service=lists_service),
        CreateList.waiting_for_messages,
        F.data == "list_ready",
    )
    router.callback_query.register(
        process_number_click,
        CreateList.table_dump_ready,
        NumberCallback.filter(),
    )
    router.callback_query.register(
        partial(role_click, service=lists_service),
        CreateList.table_dump_ready,
        RoleSelectCallback.filter(),
    )
    router.callback_query.register(
        partial(process_dump_ready, service=lists_service),
        CreateList.table_dump_ready,
        F.data == "dump_list_ready",
    )
    router.callback_query.register(
        process_dump_reset,
        CreateList.table_dump_ready,
        F.data == "dump_list_reset",
    )
    return router
