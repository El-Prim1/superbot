import asyncio
import logging

from dotenv import load_dotenv
load_dotenv()

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.types.error_event import ErrorEvent

from config.settings import BOT_TOKEN, PORT
from core.logging import setup_logging
from handlers import main_router

setup_logging()
logger = logging.getLogger(__name__)

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not configured. Set it in the environment or .env file.")


async def handle_health(request):
    return web.Response(text="OK")


async def main():
    app = web.Application()
    app.router.add_get("/health", handle_health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info("HTTP health server started on port %s", PORT)

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(main_router)

    @dp.errors()
    async def global_error_handler(event: ErrorEvent) -> None:
        logger.exception(
            "Unhandled exception while processing Telegram update %s",
            event.update.update_id if event.update else None,
        )

    try:
        await bot.delete_webhook()
        logger.info("Starting Telegram Bot Polling...")
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await runner.cleanup()
        logger.info("Application stopped")


if __name__ == "__main__":
    asyncio.run(main())
