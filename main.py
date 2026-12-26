import asyncio
import logging
from dataclasses import replace
from functools import partial
from types import SimpleNamespace

from dotenv import load_dotenv
load_dotenv()

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.types.error_event import ErrorEvent

from config.settings import BOT_TOKEN, DATABASE_URL, PORT
from core.logging import setup_logging
from handlers.group import create_group_router
from handlers.private import create_private_router
from infrastructure.db import repositories
from infrastructure.db.migrate import run_migrations
from infrastructure.db.pool import close_pool, create_pool
from infrastructure.scheduler import ZovBotScheduler
from infrastructure.telegram.convene import TelegramConveneAdapter
from infrastructure.telegram.notify import TelegramNotifyAdapter
from infrastructure.telegram.private import TelegramPrivateReadAdapter
from services.group.convene import ConveneService
from services.group.orchestration import ConveneOrchestrator
from services.mute.service import MuteService
from services.notify.service import NotifyService
from services.user.settings import UserSettingsService

setup_logging()
logger = logging.getLogger(__name__)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not configured. Set it in the environment or .env file.")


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

    dispatcher = Dispatcher()
    dispatcher.include_router(
        create_group_router(
            orchestrator=orchestrator,
            mute=mute,
            membership=repository,
        )
    )
    dispatcher.include_router(create_private_router(settings))
    return dispatcher, scheduler


async def main():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not configured.")

    pool = None
    bot = None
    scheduler = None
    runner = None
    try:
        pool = await create_pool(DATABASE_URL)
        await run_migrations(pool)
        bot = Bot(token=BOT_TOKEN)
        dp, scheduler = _build_application(bot, pool)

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
        await dp.start_polling(bot)
    finally:
        try:
            if scheduler is not None:
                await scheduler.stop()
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
