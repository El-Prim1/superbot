import asyncio
import logging
from dataclasses import replace
from functools import partial
from types import SimpleNamespace

from dotenv import load_dotenv
load_dotenv()

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.strategy import FSMStrategy
from aiogram.types.error_event import ErrorEvent

from config.settings import BOT_TOKEN, DATABASE_URL, PORT
from core.logging import setup_logging
from handlers.group import create_group_router
from handlers.mafia.router import create_mafia_root_router
from handlers.module_routing import ModuleRoutingSnapshotMiddleware
from handlers.private import create_private_router
from handlers.system import create_system_router
from infrastructure.db import repositories
from infrastructure.db.migrate import run_migrations
from infrastructure.db.pool import close_pool, create_pool
from infrastructure.mafia.fsm_activity import (
    MafiaFsmCleanupWorker,
    MafiaSessionActivityRegistry,
)
from infrastructure.mafia.lifecycle import MafiaFsmLifecycle, MafiaFsmStorage
from infrastructure.scheduler import ZovBotScheduler
from infrastructure.telegram.convene import TelegramConveneAdapter
from infrastructure.telegram.notify import TelegramNotifyAdapter
from infrastructure.telegram.private import TelegramPrivateReadAdapter
from services.group.convene import ConveneService
from services.group.orchestration import ConveneOrchestrator
from services.mute.service import MuteService
from services.module_preferences.service import UserModulePreferenceService
from services.notify.service import NotifyService
from services.user.settings import UserSettingsService
from handlers.mafia.middleware import MafiaFsmMiddleware

setup_logging()
logger = logging.getLogger(__name__)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not configured. Set it in the environment or .env file.")


class _ApplicationDispatcher(Dispatcher):
    def __init__(self, *, scheduler: ZovBotScheduler, **kwargs) -> None:
        super().__init__(**kwargs)
        self._scheduler = scheduler
        self._scheduler_stopped = False

    async def stop_scheduler(self) -> None:
        if self._scheduler_stopped:
            return
        await self._scheduler.stop()
        self._scheduler_stopped = True

    async def emit_shutdown(self, *args, **kwargs) -> None:
        errors: list[BaseException] = []
        try:
            await self.stop_scheduler()
        except BaseException as error:
            errors.append(error)
        try:
            await super().emit_shutdown(*args, **kwargs)
        except BaseException as error:
            errors.append(error)

        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise BaseExceptionGroup(
                "Application module shutdown failed",
                errors,
            )


async def handle_health(request):
    return web.Response(text="OK")


def _repositories_for_pool(pool):
    names = (
        "add_or_update_user",
        "ensure_group",
        "mark_group_departed",
        "restore_group",
        "cleanup_expired_groups",
        "remove_user",
        "get_user_count",
        "migrate_chat_id",
        "get_users_for_chat",
        "get_dm_user_ids",
        "get_active_module",
        "set_active_module",
        "try_start_convene",
        "get_convene_state",
        "stop_convene",
        "finalize_convene",
        "set_mute",
        "get_mute",
        "clear_mute",
        "set_global_mute",
        "get_global_mute",
        "clear_global_mute",
        "clear_global_mute_for_chat",
        "remove_global_mute_for_chat",
        "is_global_mute_cleared_for_chat",
        "add_dm_user",
        "get_user_chats",
        "set_user_mode",
        "remove_chat",
        "get_global_mute_pin",
        "delete_global_mute_pin",
        "get_pending_global_mute_unpin_operations",
        "get_global_mute_unpin_operation",
        "claim_global_mute_unpin_operation",
        "recover_expired_global_mute_unpin_operations",
        "return_global_mute_unpin_operation_to_pending",
        "fail_global_mute_unpin_operation",
        "complete_global_mute_unpin_operation",
        "delete_pending_global_mute_unpin_operation",
    )
    bound = {name: partial(getattr(repositories, name), pool) for name in names}
    bound["create_global_mute_unpin_operation_for_user"] = partial(
        repositories.create_global_mute_unpin_operation_for_user, pool
    )
    return SimpleNamespace(**bound)


def _build_application(bot: Bot, pool):
    repository = _repositories_for_pool(pool)
    private_telegram = TelegramPrivateReadAdapter(bot)
    mute = MuteService(repository)
    convene = ConveneService(repository, repository, mute=mute)
    notify = NotifyService(repository, TelegramNotifyAdapter(bot))
    orchestrator = ConveneOrchestrator(
        convene,
        TelegramConveneAdapter(bot),
        notify,
    )
    settings = UserSettingsService(
        repository=repository,
        telegram=private_telegram,
        mute=mute,
    )
    scheduler = ZovBotScheduler(repository, private_telegram, settings)
    settings = replace(settings, scheduler=scheduler)

    preferences = UserModulePreferenceService(repository)
    lifecycle = MafiaFsmLifecycle()
    activity = MafiaSessionActivityRegistry()
    fsm_storage = MafiaFsmStorage(MemoryStorage(), lifecycle)
    dispatcher = _ApplicationDispatcher(
        scheduler=scheduler,
        storage=fsm_storage,
        fsm_strategy=FSMStrategy.USER_IN_CHAT,
    )
    dispatcher.update.outer_middleware(
        ModuleRoutingSnapshotMiddleware(preferences)
    )

    internal_marker = object()
    mafia_cleanup = MafiaFsmCleanupWorker(
        fsm_storage,
        activity,
        lifecycle=lifecycle,
    )
    mafia_middleware = MafiaFsmMiddleware(activity)
    mafia_root = create_mafia_root_router(
        bot=bot,
        storage=fsm_storage,
        dispatcher=dispatcher,
        middleware=mafia_middleware,
        lifecycle=lifecycle,
        internal_marker=internal_marker,
    )
    system_router = create_system_router(
        preferences=preferences,
        settings=settings,
        group_router=create_group_router(
            orchestrator=orchestrator,
            mute=mute,
            membership=repository,
        ),
        private_router=create_private_router(settings),
        mafia_root_router=mafia_root,
        internal_marker=internal_marker,
    )
    dispatcher.include_router(system_router)

    async def start_mafia_cleanup() -> None:
        mafia_cleanup.start()

    dispatcher.startup.register(start_mafia_cleanup)
    return dispatcher, scheduler, fsm_storage


async def main():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured.")

    pool = None
    bot = None
    scheduler = None
    dp = None
    fsm_storage = None
    runner = None
    try:
        pool = await create_pool(DATABASE_URL)
        await run_migrations(pool)
        bot = Bot(token=BOT_TOKEN)
        dp, scheduler, fsm_storage = _build_application(bot, pool)

        @dp.errors()
        async def global_error_handler(event: ErrorEvent) -> None:
            logger.exception(
                "Unhandled exception while processing Telegram update %s",
                event.update.update_id if event.update else None,
            )

        await scheduler.start()

        app = web.Application()
        app.router.add_get("/health", handle_health)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", PORT)
        await site.start()
        logger.info("HTTP health server started on port %s", PORT)

        await bot.delete_webhook()
        logger.info("Starting Telegram Bot Polling...")
        await dp.start_polling(bot, close_bot_session=False)
    finally:
        try:
            if dp is not None:
                await dp.stop_scheduler()
            elif scheduler is not None:
                await scheduler.stop()
        finally:
            try:
                if fsm_storage is not None:
                    await fsm_storage.close()
            finally:
                try:
                    if bot is not None:
                        await bot.session.close()
                finally:
                    try:
                        if pool is not None:
                            await close_pool(pool)
                    finally:
                        if runner is not None:
                            await runner.cleanup()
        logger.info("Application stopped")


if __name__ == "__main__":
    asyncio.run(main())
