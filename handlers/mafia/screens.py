import logging
from typing import Any

from aiogram import Bot, types
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext

from handlers.mafia.ui.navigation import add_back_button


logger = logging.getLogger(__name__)

HISTORY_KEY = "_navigation_history"
CURRENT_SCREEN_KEY = "_navigation_current_screen"
MAIN_MESSAGE_ID_KEY = "main_message_id"
_PRESERVED_KEYS = (HISTORY_KEY, CURRENT_SCREEN_KEY, MAIN_MESSAGE_ID_KEY)


async def reset_workflow_state(state: FSMContext) -> None:
    data = await state.get_data()
    preserved = {key: data[key] for key in _PRESERVED_KEYS if key in data}
    await state.clear()
    if preserved:
        await state.update_data(**preserved)


def _screen_snapshot(
    data: dict[str, Any],
    state_name: str | None,
) -> dict[str, Any]:
    workflow_data = {key: value for key, value in data.items() if key not in _PRESERVED_KEYS}
    return {"state": state_name, "data": workflow_data}


def _same_screen(left: dict[str, Any] | None, right: dict[str, Any]) -> bool:
    if not left:
        return False
    return all(
        left.get(key) == right.get(key)
        for key in ("state", "data", "text", "parse_mode", "reply_markup")
    )


async def send_or_edit_screen(
    bot: Bot,
    chat_id: int,
    state: FSMContext,
    text: str,
    reply_markup: types.InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "HTML",
    record_history: bool = True,
    show_back: bool = True,
    force_new: bool = False,
) -> types.Message | None:
    data = await state.get_data()
    if not record_history:
        data[HISTORY_KEY] = []
        await state.update_data(**{HISTORY_KEY: []})

    main_message_id = data.get(MAIN_MESSAGE_ID_KEY)
    state_name = await state.get_state()
    current_snapshot = data.get(CURRENT_SCREEN_KEY)
    next_snapshot = _screen_snapshot(data, state_name)
    rendered_markup = add_back_button(reply_markup) if show_back else reply_markup
    next_snapshot.update(
        {
            "text": text,
            "parse_mode": parse_mode,
            "reply_markup": (
                rendered_markup.model_dump() if rendered_markup else None
            ),
        }
    )

    if record_history:
        history = list(data.get(HISTORY_KEY, []))
        if current_snapshot and not _same_screen(current_snapshot, next_snapshot):
            history.append(
                {
                    "screen": current_snapshot,
                    "text": current_snapshot.get("text", ""),
                    "parse_mode": current_snapshot.get("parse_mode"),
                    "reply_markup": current_snapshot.get("reply_markup"),
                }
            )
        elif not current_snapshot and not history:
            history.append(
                {
                    "screen": next_snapshot,
                    "text": next_snapshot.get("text", ""),
                    "parse_mode": next_snapshot.get("parse_mode"),
                    "reply_markup": next_snapshot.get("reply_markup"),
                }
            )
        await state.update_data(**{HISTORY_KEY: history[-30:]})

    await state.update_data(**{CURRENT_SCREEN_KEY: next_snapshot})

    if main_message_id and not force_new:
        try:
            edited = await bot.edit_message_text(
                text=text,
                chat_id=chat_id,
                message_id=main_message_id,
                reply_markup=rendered_markup,
                parse_mode=parse_mode,
            )
            return edited if isinstance(edited, types.Message) else None
        except TelegramBadRequest as error:
            error_message = str(error).lower()
            if "message is not modified" in error_message:
                return None
            if any(
                phrase in error_message
                for phrase in (
                    "message to edit not found",
                    "message can't be edited",
                    "message to delete not found",
                    "chat not found",
                )
            ):
                logger.warning(
                    "Mafia screen %s was lost or cannot be edited; "
                    "sending a replacement",
                    main_message_id,
                )
            else:
                raise
        except TelegramAPIError:
            logger.exception("Telegram API failed while editing a Mafia screen")

    try:
        new_message = await bot.send_message(
            chat_id=chat_id,
            text=text,
            reply_markup=rendered_markup,
            parse_mode=parse_mode,
        )
    except TelegramAPIError:
        logger.exception("Telegram API failed while sending a Mafia screen")
        return None

    await state.update_data(**{MAIN_MESSAGE_ID_KEY: new_message.message_id})
    return new_message
