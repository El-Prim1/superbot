import html
from functools import partial

from aiogram import F, Bot, Router, types
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext

from domain.mafia.models import ForwardOrigin
from domain.mafia.reveal import REVEAL_TEMPLATES, ROLE_NAMES
from handlers.mafia.reveal_states import (
    NumberCallback,
    RevealState,
    RoleCallback,
    TemplateSelectCallback,
)
from handlers.mafia.screens import reset_workflow_state, send_or_edit_screen
from handlers.mafia.ui import texts
from handlers.mafia.ui.keyboards import (
    get_copy_keyboard,
    get_number_keyboard,
    get_reveal_role_keyboard,
    get_template_selection_keyboard,
    make_inline_buttons,
)
from handlers.mafia.ui.navigation import BACK_CALLBACK, BACK_TEXT
from services.mafia.reveal import RevealService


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


async def _show_loaded_players(
    *,
    bot: Bot,
    chat_id: int,
    state: FSMContext,
    players: tuple[tuple[int, str], ...],
) -> None:
    players_map = dict(players)
    await state.update_data(table_players=players_map)
    await send_or_edit_screen(
        bot=bot,
        chat_id=chat_id,
        state=state,
        text=texts.REVEAL_DUMP_LOADED_TEXT.format(count=len(players_map)),
        reply_markup=get_number_keyboard(players_map),
        parse_mode="HTML",
    )


async def _send_sheriff_options(
    *,
    bot: Bot,
    chat_id: int,
    state: FSMContext,
    service: RevealService,
    target_name: str,
) -> None:
    output = service.build_target_output("sherif", target_name)
    sent_message_ids = []
    for index, template in enumerate(output.texts):
        text = texts.REVEAL_TEMPLATE_CANDIDATE_TEXT.format(
            number=index + 1,
            result=template.html,
        )
        message = await bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=get_template_selection_keyboard(index, template.raw),
            parse_mode="HTML",
        )
        sent_message_ids.append(message.message_id)
    await state.update_data(sheriff_messages=sent_message_ids)


async def _send_target_result(
    *,
    bot: Bot,
    chat_id: int,
    service: RevealService,
    role_key: str,
    target_name: str,
    prefix: str,
    first_target: str | None = None,
) -> None:
    output = service.build_target_output(
        role_key,
        target_name,
        first_target=first_target,
    )
    template = output.texts[0]
    await bot.send_message(
        chat_id=chat_id,
        text=f"{prefix}{template.html}",
        reply_markup=get_copy_keyboard(template.raw),
        parse_mode="HTML",
    )


async def process_dummy_reveal_start(
    callback: types.CallbackQuery,
    state: FSMContext,
    bot: Bot,
) -> None:
    if callback.message is None:
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    await reset_workflow_state(state)
    await send_or_edit_screen(
        bot=bot,
        chat_id=callback.message.chat.id,
        state=state,
        text=texts.REVEAL_START_TEXT,
        reply_markup=get_reveal_role_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


async def role_selection(
    callback: types.CallbackQuery,
    callback_data: RoleCallback,
    state: FSMContext,
    bot: Bot,
) -> None:
    if callback.message is None:
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    role_key = callback_data.role_key
    await state.set_state(RevealState.waiting_for_number_or_forward)
    await state.update_data(
        selected_role=role_key,
        table_players={},
        homeless_first_target=None,
        sheriff_messages=[],
    )

    role_title = ROLE_NAMES.get(role_key, "Неизвестная роль")
    extra_text = (
        "к которому придешь\n"
        if role_title == ROLE_NAMES["homeless"]
        else "\n"
    )
    await send_or_edit_screen(
        bot=bot,
        chat_id=callback.message.chat.id,
        state=state,
        text=texts.REVEAL_ROLE_SELECTION_TEXT.format(
            role_title=role_title,
            extra_text=extra_text,
        ),
        reply_markup=make_inline_buttons({BACK_TEXT: BACK_CALLBACK}, sizes=(1,)),
        parse_mode="HTML",
    )
    await callback.answer()


async def number_click(
    callback: types.CallbackQuery,
    callback_data: NumberCallback,
    state: FSMContext,
    bot: Bot,
    service: RevealService,
) -> None:
    message = callback.message
    if message is None:
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    data = await state.get_data()
    role_key = data.get("selected_role")
    table_players = data.get("table_players", {})
    if not role_key or role_key not in REVEAL_TEMPLATES:
        await callback.answer(texts.REVEAL_MISSING_ROLE_ALERT, show_alert=True)
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_MISSING_ROLE,
            reply_markup=make_inline_buttons({BACK_TEXT: BACK_CALLBACK}, sizes=(1,)),
        )
        await reset_workflow_state(state)
        return

    target_name = table_players.get(
        callback_data.number,
        f"игрок №{callback_data.number}",
    )
    if role_key == "sherif":
        await _send_sheriff_options(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            service=service,
            target_name=target_name,
        )
    elif role_key == "homeless":
        first_target = data.get("homeless_first_target")
        if not first_target:
            await state.update_data(homeless_first_target=target_name)
            await send_or_edit_screen(
                bot=bot,
                chat_id=message.chat.id,
                state=state,
                text=texts.REVEAL_HOMELESS_FIRST_NUMBER_TEXT.format(
                    target=html.escape(target_name),
                ),
                reply_markup=get_number_keyboard(table_players),
                parse_mode="HTML",
            )
            await callback.answer()
            return
        await _send_target_result(
            bot=bot,
            chat_id=message.chat.id,
            service=service,
            role_key=role_key,
            target_name=target_name,
            first_target=first_target,
            prefix=texts.REVEAL_NUMBER_RESULT_PREFIX,
        )
    else:
        await _send_target_result(
            bot=bot,
            chat_id=message.chat.id,
            service=service,
            role_key=role_key,
            target_name=target_name,
            prefix=texts.REVEAL_NUMBER_RESULT_PREFIX,
        )

    await callback.answer()
    await state.update_data(homeless_first_target=None)


async def template_selection(
    callback: types.CallbackQuery,
    callback_data: TemplateSelectCallback,
    state: FSMContext,
    bot: Bot,
) -> None:
    message = callback.message
    if message is None:
        return
    if not isinstance(message, types.Message):
        await callback.answer(texts.MESSAGE_ACCESS_ERROR_ALERT, show_alert=True)
        return

    data = await state.get_data()
    message_ids: list[int] = data.get("sheriff_messages", [])
    for message_id in message_ids:
        if message_id == message.message_id:
            continue
        try:
            await bot.delete_message(
                chat_id=message.chat.id,
                message_id=message_id,
            )
        except TelegramAPIError:
            continue

    markup = message.reply_markup
    if markup and len(markup.inline_keyboard) >= 2:
        await message.edit_reply_markup(
            reply_markup=types.InlineKeyboardMarkup(
                inline_keyboard=markup.inline_keyboard[:2],
            )
        )
    await callback.answer(texts.REVEAL_TEMPLATE_SELECTED_ALERT)
    await state.update_data(sheriff_messages=[])


async def forwarded_reveal(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
    service: RevealService,
) -> None:
    result = service.process_forwarded_input(
        text=message.text,
        caption=message.caption,
        origin=_as_forward_origin(message.forward_origin),
    )
    if result.status == "player_dump":
        await _show_loaded_players(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            players=result.players,
        )
        return
    if result.status == "invalid_dump":
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_INVALID_DUMP_TEXT,
        )
        return

    data = await state.get_data()
    role_key = data.get("selected_role")
    if not role_key or role_key not in REVEAL_TEMPLATES:
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_MISSING_ROLE,
        )
        await reset_workflow_state(state)
        return

    if result.status == "missing_origin":
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_MISSING_FORWARD,
        )
        return
    if result.status == "bot_sender":
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_FORWARDED_BOT_NOTICE,
        )
        return
    if result.status == "unknown_sender":
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_FORWARDED_NAME_UNKNOWN,
        )
        return

    target_name = result.sender_name
    if target_name is None:
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.REVEAL_FORWARDED_NAME_UNKNOWN,
        )
        return

    if role_key == "sherif":
        await _send_sheriff_options(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            service=service,
            target_name=target_name,
        )
    elif role_key == "homeless":
        first_target = data.get("homeless_first_target")
        if not first_target:
            await state.update_data(homeless_first_target=target_name)
            await send_or_edit_screen(
                bot=bot,
                chat_id=message.chat.id,
                state=state,
                text=texts.REVEAL_HOMELESS_FIRST_FORWARD_TEXT.format(
                    target=html.escape(target_name),
                ),
                parse_mode="HTML",
            )
            return
        await _send_target_result(
            bot=bot,
            chat_id=message.chat.id,
            service=service,
            role_key=role_key,
            target_name=target_name,
            first_target=first_target,
            prefix=texts.REVEAL_FORWARDED_RESULT_PREFIX,
        )
    else:
        await _send_target_result(
            bot=bot,
            chat_id=message.chat.id,
            service=service,
            role_key=role_key,
            target_name=target_name,
            prefix=texts.REVEAL_FORWARDED_RESULT_PREFIX,
        )
    await state.update_data(homeless_first_target=None)


async def process_table_dump(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
    service: RevealService,
) -> None:
    result = service.parse_player_input(message.text or message.caption or "")
    if result.status == "valid":
        await _show_loaded_players(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            players=result.players,
        )
        return
    await send_or_edit_screen(
        bot=bot,
        chat_id=message.chat.id,
        state=state,
        text=texts.REVEAL_INVALID_DUMP_TEXT,
    )


def create_reveal_router(service: RevealService | None = None) -> Router:
    reveal_service = service or RevealService()
    router = Router(name="mafia-reveal")

    router.callback_query.register(
        process_dummy_reveal_start,
        F.data == "dummy_reveal",
    )
    router.callback_query.register(role_selection, RoleCallback.filter())
    router.callback_query.register(
        partial(number_click, service=reveal_service),
        RevealState.waiting_for_number_or_forward,
        NumberCallback.filter(),
    )
    router.callback_query.register(
        template_selection,
        TemplateSelectCallback.filter(),
    )
    router.message.register(
        partial(forwarded_reveal, service=reveal_service),
        RevealState.waiting_for_number_or_forward,
        F.forward_origin,
    )
    router.message.register(
        partial(process_table_dump, service=reveal_service),
        RevealState.waiting_for_number_or_forward,
        F.text | F.caption,
    )
    return router
