import asyncio
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramNotFound

from config.settings import (
    SCHEDULER_TIMEZONE,
    WEEKLY_REMINDER_DAY,
    WEEKLY_REMINDER_HOUR,
    WEEKLY_REMINDER_MINUTE,
)
from infrastructure.scheduler.ports import (
    SchedulerRepositoryPort,
    SchedulerTelegramPort,
)
from infrastructure.telegram.keyboards import settings_keyboard
from services.user.settings import UserSettingsService, build_settings_reminder_text


logger = logging.getLogger(__name__)

WEEKDAY_NAMES = {
    "monday": "mon",
    "tuesday": "tue",
    "wednesday": "wed",
    "thursday": "thu",
    "friday": "fri",
    "saturday": "sat",
    "sunday": "sun",
}


@dataclass(frozen=True, slots=True)
class SchedulerConfig:
    timezone: str = SCHEDULER_TIMEZONE
    weekly_reminder_day: str = WEEKLY_REMINDER_DAY
    weekly_reminder_hour: int = WEEKLY_REMINDER_HOUR
    weekly_reminder_minute: int = WEEKLY_REMINDER_MINUTE


class ZovBotScheduler:
    """Independent APScheduler registration and lifecycle for ZovBot jobs."""

    WEEKLY_JOB_ID = "zovbot:weekly_reminders"
    UNPIN_JOB_PREFIX = "zovbot:global_mute_unpin:"

    def __init__(
        self,
        repository: SchedulerRepositoryPort,
        telegram: SchedulerTelegramPort,
        settings: UserSettingsService,
        *,
        config: SchedulerConfig | None = None,
        scheduler: AsyncIOScheduler | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
        delay: Callable[[], float] = lambda: random.uniform(0.3, 0.8),
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._repository = repository
        self._telegram = telegram
        self._settings = settings
        self._config = config or SchedulerConfig()
        self._scheduler = scheduler or AsyncIOScheduler(
            timezone=ZoneInfo(self._config.timezone)
        )
        self._sleep = sleep
        self._delay = delay
        self._clock = clock

    @property
    def scheduler(self) -> AsyncIOScheduler:
        return self._scheduler

    def register_zovbot_jobs(self) -> None:
        weekday = WEEKDAY_NAMES.get(
            self._config.weekly_reminder_day.lower(),
            self._config.weekly_reminder_day,
        )
        self._scheduler.add_job(
            self._send_weekly_reminders,
            "cron",
            day_of_week=weekday,
            hour=self._config.weekly_reminder_hour,
            minute=self._config.weekly_reminder_minute,
            id=self.WEEKLY_JOB_ID,
            replace_existing=True,
        )

    async def start(self) -> None:
        if self._scheduler.running:
            return
        self.register_zovbot_jobs()
        self._scheduler.start()
        try:
            await self._restore_global_mute_pins()
        except BaseException:
            self._scheduler.shutdown(wait=False)
            raise
        logger.info("ZovBot scheduler started with timezone %s", self._config.timezone)

    async def stop(self) -> None:
        if not self._scheduler.running:
            return
        self._scheduler.shutdown(wait=True)
        logger.info("ZovBot scheduler stopped")

    def schedule_global_mute_unpin(
        self,
        user_id: int,
        chat_id: int,
        message_id: int,
        muted_until: int,
    ) -> None:
        if not self._scheduler.running:
            logger.warning(
                "Scheduler is not running; global mute pin for user %s will be restored on restart",
                user_id,
            )
            return
        self._scheduler.add_job(
            self._unpin_global_mute,
            "date",
            run_date=datetime.fromtimestamp(
                muted_until,
                tz=ZoneInfo(self._config.timezone),
            ),
            args=[user_id, chat_id, message_id, muted_until],
            id=self._unpin_job_id(user_id),
            replace_existing=True,
        )

    def cancel_global_mute_unpin(self, user_id: int) -> None:
        if not self._scheduler.running:
            return
        try:
            self._scheduler.remove_job(self._unpin_job_id(user_id))
        except JobLookupError:
            return
        except Exception:
            logger.exception("Failed to cancel global mute unpin job for user %s", user_id)

    async def _unpin_global_mute(
        self,
        user_id: int,
        chat_id: int,
        message_id: int,
        scheduled_until: int,
    ) -> None:
        pin = await self._repository.get_global_mute_pin(user_id)
        if not pin:
            return
        if (
            int(pin["chat_id"]) != chat_id
            or int(pin["message_id"]) != message_id
            or int(pin["muted_until"]) != scheduled_until
        ):
            logger.info("Ignoring stale global mute unpin job for user %s", user_id)
            return

        current_until = await self._repository.get_global_mute(user_id)
        if current_until > scheduled_until:
            logger.info(
                "Ignoring expired global mute job after mute extension for user %s",
                user_id,
            )
            return
        try:
            await self._telegram.unpin_chat_message(chat_id, message_id)
        except (TelegramBadRequest, TelegramNotFound) as exc:
            logger.info(
                "Global mute message for user %s is already absent: %s",
                user_id,
                exc,
            )
        except TelegramAPIError as exc:
            logger.warning(
                "Failed to unpin global mute message for user %s: %s",
                user_id,
                exc,
            )
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Unexpected error unpinning global mute message for user %s",
                user_id,
            )
            return
        await self._repository.delete_global_mute_pin(user_id)

    async def _restore_global_mute_pins(self) -> None:
        now = int(self._clock())
        for pin in await self._repository.get_pending_global_mute_pins():
            user_id = int(pin["user_id"])
            chat_id = int(pin["chat_id"])
            message_id = int(pin["message_id"])
            muted_until = int(pin["muted_until"])
            if muted_until <= now:
                await self._unpin_global_mute(
                    user_id,
                    chat_id,
                    message_id,
                    muted_until,
                )
            else:
                self.schedule_global_mute_unpin(
                    user_id,
                    chat_id,
                    message_id,
                    muted_until,
                )

    async def _send_weekly_reminders(self) -> None:
        for user_id in await self._repository.get_dm_user_ids():
            try:
                chats = await self._settings.get_user_chats(int(user_id))
                if not chats:
                    continue
                text = build_settings_reminder_text(
                    chats,
                    now=int(self._clock()),
                    timezone=self._config.timezone,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Failed to prepare weekly reminder for user %s", user_id)
                continue
            if not text:
                continue
            try:
                await self._telegram.send_message(
                    int(user_id),
                    text,
                    reply_markup=settings_keyboard(chats),
                    disable_web_page_preview=True,
                )
            except asyncio.CancelledError:
                raise
            except TelegramAPIError as exc:
                logger.error("Weekly reminder failed for user %s: %s", user_id, exc)
            except Exception:
                logger.exception("Unexpected weekly reminder error for user %s", user_id)
            await self._sleep(self._delay())

    def _unpin_job_id(self, user_id: int) -> str:
        return f"{self.UNPIN_JOB_PREFIX}{user_id}"
