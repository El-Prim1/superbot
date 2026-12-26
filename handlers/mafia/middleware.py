import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, TelegramObject

from handlers.mafia.ui.texts import AUTO_DELETE_EXEMPT_REPLY_TEXTS
from infrastructure.mafia.fsm_activity import (
    MafiaSessionActivityRegistry,
    is_mafia_fsm_state,
)


logger = logging.getLogger(__name__)


class MafiaFsmMiddleware(BaseMiddleware):
    """Install as outer middleware so events reserve the session before filters."""

    def __init__(
        self,
        activity: MafiaSessionActivityRegistry,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._activity = activity
        self._clock = clock

    async def __call__(
        self,
        handler: Callable[
            [TelegramObject, dict[str, Any]],
            Awaitable[Any],
        ],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        state = data.get("state")
        if not isinstance(state, FSMContext):
            return await handler(event, data)

        key = state.key
        self._activity.begin_event(key)
        try:
            async with self._activity.session_lock(key):
                active_on_entry = is_mafia_fsm_state(await state.get_state())
                if active_on_entry:
                    self._activity.touch(key, at=self._clock())
                else:
                    self._activity.remove(key)

                if (
                    active_on_entry
                    and isinstance(event, Message)
                    and event.text not in AUTO_DELETE_EXEMPT_REPLY_TEXTS
                ):
                    try:
                        await event.delete()
                    except TelegramAPIError:
                        logger.warning(
                            "Telegram could not delete an incoming Mafia message; "
                            "continuing handler processing"
                        )

                try:
                    return await handler(event, data)
                finally:
                    active_on_exit = is_mafia_fsm_state(
                        await state.get_state()
                    )
                    if active_on_exit:
                        if not active_on_entry:
                            self._activity.touch(key, at=self._clock())
                    else:
                        self._activity.remove(key)
        finally:
            self._activity.end_event(key)
