import asyncio
from collections.abc import Awaitable, Callable

from aiogram import Bot, Dispatcher, Router
from aiogram.fsm.storage.base import BaseStorage

from handlers.mafia.advocate import create_advocate_router
from handlers.mafia.middleware import MafiaFsmMiddleware
from handlers.mafia.lists import create_lists_router
from handlers.mafia.reveal import create_reveal_router
from infrastructure.mafia.lifecycle import MafiaFsmLifecycle


def create_mafia_root_router(
    *,
    bot: Bot,
    storage: BaseStorage,
    dispatcher: Dispatcher,
    middleware: MafiaFsmMiddleware,
    lifecycle: MafiaFsmLifecycle,
    internal_marker: object,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Router:
    router = Router(name="mafia-root")
    router.message.outer_middleware(middleware)
    router.callback_query.outer_middleware(middleware)
    router.include_router(create_reveal_router())
    router.include_router(create_lists_router())
    router.include_router(
        create_advocate_router(
            bot=bot,
            storage=storage,
            dispatcher=dispatcher,
            internal_marker=internal_marker,
            lifecycle=lifecycle,
            sleep=sleep,
        )
    )
    return router
