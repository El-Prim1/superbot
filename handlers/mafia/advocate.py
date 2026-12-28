import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from uuid import uuid4

from aiogram import Bot, Dispatcher, F, Router, html, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import BaseStorage, StorageKey

from domain.mafia.models import AdvocateSummary
from handlers.mafia.advocate_states import AdvocateState
from handlers.mafia.screens import send_or_edit_screen
from handlers.mafia.ui import texts
from handlers.mafia.ui.keyboards import (
    get_advocate_menu_kb,
    get_advocate_reset_keyboard,
    get_advocate_start_keyboard,
)
from infrastructure.mafia.lifecycle import MafiaFsmLifecycle
from handlers.routing_context import ADVOCATE_INTERNAL_MARKER_KEY
from services.mafia.advocate import (
    BATCH_DEBOUNCE_DELAY,
    AdvocateService,
)
from services.mafia.ports import (
    AdvocateSession,
    AdvocateSessionKey,
)


logger = logging.getLogger(__name__)

_INTERNAL_DEBOUNCE_CALLBACK = "__advocate_debounce_flush__"


def _storage_key(session_key: AdvocateSessionKey) -> StorageKey:
    return StorageKey(
        bot_id=session_key.bot_id,
        chat_id=session_key.chat_id,
        user_id=session_key.user_id,
        thread_id=session_key.thread_id,
        business_connection_id=session_key.business_connection_id,
        destiny=session_key.destiny,
    )


def _session_key(state: FSMContext) -> AdvocateSessionKey:
    return AdvocateSessionKey(
        bot_id=state.key.bot_id,
        chat_id=state.key.chat_id,
        user_id=state.key.user_id,
        thread_id=state.key.thread_id,
        business_connection_id=state.key.business_connection_id,
        destiny=state.key.destiny,
    )


def _internal_debounce_update(
    bot: Bot,
    session_key: AdvocateSessionKey,
) -> types.Update:
    user = types.User(
        id=session_key.user_id,
        is_bot=False,
        first_name="Advocate",
    )
    message = types.Message(
        message_id=0,
        date=datetime.now(timezone.utc),
        chat=types.Chat(id=session_key.chat_id, type="private"),
        from_user=user,
        message_thread_id=session_key.thread_id,
        is_topic_message=session_key.thread_id is not None,
        business_connection_id=session_key.business_connection_id,
    ).as_(bot)
    callback = types.CallbackQuery(
        id=f"advocate-debounce-{uuid4().hex}",
        from_user=user,
        chat_instance="advocate-internal",
        message=message,
        data=_INTERNAL_DEBOUNCE_CALLBACK,
    ).as_(bot)
    return types.Update(
        update_id=uuid4().int % (2**31),
        callback_query=callback,
    ).as_(bot)


class _FsmAdvocateSessionPort:
    def __init__(self, storage: BaseStorage) -> None:
        self._storage = storage

    async def get_session(
        self,
        session_key: AdvocateSessionKey,
    ) -> AdvocateSession | None:
        data = await FSMContext(self._storage, _storage_key(session_key)).get_data()
        if "players" not in data and "all_excluded" not in data:
            return None
        return AdvocateSession(
            players=tuple(data.get("players", ())),
            all_excluded=tuple(data.get("all_excluded", ())),
        )

    async def save_session(
        self,
        session_key: AdvocateSessionKey,
        session: AdvocateSession,
    ) -> None:
        await FSMContext(self._storage, _storage_key(session_key)).update_data(
            players=session.players,
            all_excluded=session.all_excluded,
        )


class _FsmAdvocateResponsePort:
    def __init__(self, bot: Bot, storage: BaseStorage) -> None:
        self._bot = bot
        self._storage = storage

    async def publish(
        self,
        session_key: AdvocateSessionKey,
        summary: AdvocateSummary,
    ) -> None:
        await send_or_edit_screen(
            bot=self._bot,
            chat_id=session_key.chat_id,
            state=FSMContext(self._storage, _storage_key(session_key)),
            text=summary.text,
            reply_markup=get_advocate_menu_kb(),
            parse_mode="HTML",
        )


def create_advocate_router(
    *,
    bot: Bot,
    storage: BaseStorage,
    dispatcher: Dispatcher,
    internal_marker: object,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    lifecycle: MafiaFsmLifecycle,
) -> Router:
    service = AdvocateService(
        _FsmAdvocateSessionPort(storage),
        _FsmAdvocateResponsePort(bot, storage),
        sleep=sleep,
    )
    router = Router(name="mafia-advocate")

    async def start_advocate(
        callback: types.CallbackQuery,
        state: FSMContext,
    ) -> None:
        message = callback.message
        if message is None:
            await callback.answer(
                texts.MESSAGE_ACCESS_ERROR_ALERT,
                show_alert=True,
            )
            return

        await state.set_state(AdvocateState.waiting_for_players_list)
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.ADVOCATE_START_TEXT,
            reply_markup=get_advocate_start_keyboard(),
            parse_mode="HTML",
        )
        await callback.answer()

    async def process_initial_list(
        message: types.Message,
        state: FSMContext,
    ) -> None:
        text_content = message.text or message.caption or ""
        players = await service.start_session(
            _session_key(state),
            text_content,
        )
        if not players:
            await send_or_edit_screen(
                bot=bot,
                chat_id=message.chat.id,
                state=state,
                text=texts.ADVOCATE_INVALID_LIST_TEXT,
                parse_mode="HTML",
            )
            return

        await state.set_state(AdvocateState.active_session)
        formatted_list = "\n".join(
            f"{index}. {player}"
            for index, player in enumerate(players, start=1)
        )
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.ADVOCATE_VALID_LIST_HEADER.format(
                count=len(players),
                numbered_players=html.quote(formatted_list),
            ),
            reply_markup=get_advocate_menu_kb(),
            parse_mode="HTML",
        )

    async def finish_debounce(
        callback: types.CallbackQuery,
        state: FSMContext,
        session_key: AdvocateSessionKey,
        pending_token: object,
    ) -> None:
        if callback.data != _INTERNAL_DEBOUNCE_CALLBACK:
            return
        current_state = await state.get_state()
        if current_state != AdvocateState.active_session.state:
            await service.cancel_pending(session_key, pending_token)
            return
        await service.publish_pending(session_key, pending_token)

    async def run_debounce(
        state: FSMContext,
        session_key: AdvocateSessionKey,
        pending_token: object,
    ) -> None:
        try:
            await sleep(BATCH_DEBOUNCE_DELAY)
            update = _internal_debounce_update(bot, session_key)
            dispatch_task = asyncio.create_task(
                dispatcher.feed_update(
                    bot,
                    update,
                    **{
                        ADVOCATE_INTERNAL_MARKER_KEY: internal_marker,
                    },
                    session_key=session_key,
                    pending_token=pending_token,
                )
            )
            try:
                await asyncio.shield(dispatch_task)
            except asyncio.CancelledError as cancellation:
                if dispatch_task.done():
                    if dispatch_task.cancelled():
                        raise BaseExceptionGroup(
                            "Advocate debounce cancellation and dispatch failed",
                            [cancellation],
                        ) from None
                    dispatch_error = dispatch_task.exception()
                    if dispatch_error is not None:
                        raise BaseExceptionGroup(
                            "Advocate debounce cancellation and dispatch failed",
                            [cancellation, dispatch_error],
                        ) from None
                    raise
                try:
                    await asyncio.wait_for(
                        asyncio.shield(dispatch_task),
                        timeout=None,
                    )
                except asyncio.CancelledError:
                    if dispatch_task.done():
                        if dispatch_task.cancelled():
                            raise BaseExceptionGroup(
                                "Advocate debounce cancellation and dispatch failed",
                                [cancellation],
                            ) from None
                        dispatch_error = dispatch_task.exception()
                        if dispatch_error is not None:
                            raise BaseExceptionGroup(
                                "Advocate debounce cancellation and dispatch failed",
                                [cancellation, dispatch_error],
                            ) from None
                        raise
                    await dispatch_task
                    raise
        finally:
            await service.cancel_pending(session_key, pending_token)

    def log_task_failure(task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(
                "Advocate debounce task failed",
                exc_info=(type(error), error, error.__traceback__),
            )

    async def game_log(
        message: types.Message,
        state: FSMContext,
    ) -> None:
        log_text = message.text or message.caption
        if not log_text:
            return

        session_key = _session_key(state)
        update = await service.apply_game_log(session_key, log_text)
        if update.pending_token is None:
            return

        task = asyncio.create_task(
            run_debounce(state, session_key, update.pending_token),
            name="mafia-advocate-debounce",
        )
        lifecycle.track_task(task)
        task.add_done_callback(log_task_failure)

    async def reset_advocate(
        callback: types.CallbackQuery,
        state: FSMContext,
    ) -> None:
        message = callback.message
        if message is None:
            await callback.answer(
                texts.MESSAGE_ACCESS_ERROR_ALERT,
                show_alert=True,
            )
            return

        await service.reset_session(_session_key(state))
        await state.set_state(AdvocateState.waiting_for_players_list)
        await send_or_edit_screen(
            bot=bot,
            chat_id=message.chat.id,
            state=state,
            text=texts.ADVOCATE_RESET_TEXT,
            reply_markup=get_advocate_reset_keyboard(),
            parse_mode="HTML",
            show_back=False,
        )
        await callback.answer()

    router.callback_query.register(
        start_advocate,
        F.data == "advocate_help",
    )
    router.callback_query.register(
        reset_advocate,
        AdvocateState.active_session,
        F.data == "advocate_reset",
    )
    router.callback_query.register(
        finish_debounce,
        F.data == _INTERNAL_DEBOUNCE_CALLBACK,
    )
    router.message.register(
        process_initial_list,
        AdvocateState.waiting_for_players_list,
        F.text | F.caption,
    )
    router.message.register(
        game_log,
        AdvocateState.active_session,
        F.text | F.caption,
    )
    return router
