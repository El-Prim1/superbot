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
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramNotFound,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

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
    GROUP_CLEANUP_JOB_ID = "zovbot:group_retention_cleanup"
    UNPIN_JOB_PREFIX = "zovbot:global_mute_unpin:"
    UNPIN_MAX_ATTEMPTS = 5
    RETRY_BASE_SECONDS = 5
    RETRY_MAX_SECONDS = 300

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
        self._scheduler.add_job(
            self._cleanup_expired_groups,
            "interval",
            hours=1,
            id=self.GROUP_CLEANUP_JOB_ID,
            replace_existing=True,
        )

    async def start(self) -> None:
        if self._scheduler.running:
            return
        self.register_zovbot_jobs()
        self._scheduler.start()
        try:
            await self._restore_global_mute_pins()
            await self._cleanup_expired_groups()
        except BaseException:
            self._scheduler.shutdown(wait=False)
            raise
        logger.info("ZovBot scheduler started with timezone %s", self._config.timezone)

    async def stop(self) -> None:
        if not self._scheduler.running:
            return
        self._scheduler.shutdown(wait=True)
        logger.info("ZovBot scheduler stopped")

    async def _cleanup_expired_groups(self) -> None:
        deleted = await self._repository.cleanup_expired_groups(
            now=int(self._clock())
        )
        if deleted:
            logger.info("Removed %s expired group(s)", deleted)

    def schedule_global_mute_unpin(
        self,
        operation_id: str,
        next_attempt_at: int,
    ) -> None:
        if not self._scheduler.running:
            logger.warning("Scheduler is not running; operation %s will restore on restart", operation_id)
            return
        self._scheduler.add_job(
            self._unpin_global_mute,
            "date",
            run_date=datetime.fromtimestamp(
                max(next_attempt_at, int(self._clock())),
                tz=ZoneInfo(self._config.timezone),
            ),
            args=[operation_id],
            id=self._unpin_job_id(operation_id),
            replace_existing=True,
        )

    def cancel_global_mute_unpin(self, operation_id: str) -> None:
        if not self._scheduler.running:
            return
        try:
            self._scheduler.remove_job(self._unpin_job_id(operation_id))
        except JobLookupError:
            return
        except Exception:
            logger.exception("Failed to cancel global mute unpin operation %s", operation_id)

    async def _unpin_global_mute(self, operation_id: str) -> None:
        operation = await self._repository.get_global_mute_unpin_operation(operation_id)
        if not operation or operation["status"] == "failed":
            return
        claimed = await self._repository.claim_global_mute_unpin_operation(
            operation_id,
            now=int(self._clock()),
        )
        if claimed is None:
            return
        claim_time = int(claimed["processing_at"])
        chat_id = int(claimed["chat_id"])
        message_id = int(claimed["message_id"])
        try:
            await self._telegram.unpin_chat_message(chat_id, message_id)
        except asyncio.CancelledError:
            raise
        except (TelegramNotFound, TelegramBadRequest) as exc:
            if isinstance(exc, TelegramBadRequest) and not _message_absent(exc):
                await self._record_permanent_failure(operation_id, claim_time, exc)
                return
            await self._repository.complete_global_mute_unpin_operation(operation_id, claim_time)
            return
        except TelegramRetryAfter as exc:
            await self._retry_operation(operation_id, claim_time, exc, float(exc.retry_after))
            return
        except (TelegramNetworkError, TelegramServerError) as exc:
            exponent = max(0, int(claimed["attempt_count"]) - 1)
            delay = min(self.RETRY_BASE_SECONDS * (2**exponent), self.RETRY_MAX_SECONDS)
            await self._retry_operation(operation_id, claim_time, exc, delay)
            return
        except TelegramAPIError as exc:
            await self._record_permanent_failure(operation_id, claim_time, exc)
            return
        await self._repository.complete_global_mute_unpin_operation(operation_id, claim_time)

    async def _retry_operation(
        self,
        operation_id: str,
        processing_at: int,
        error: Exception,
        delay: float,
    ) -> None:
        next_attempt = int(self._clock() + delay)
        updated = await self._repository.return_global_mute_unpin_operation_to_pending(
            operation_id,
            processing_at,
            next_attempt,
            str(error),
            now=int(self._clock()),
            max_attempts=self.UNPIN_MAX_ATTEMPTS,
        )
        if not updated:
            return
        operation = await self._repository.get_global_mute_unpin_operation(operation_id)
        if operation and operation["status"] == "pending":
            self.schedule_global_mute_unpin(operation_id, next_attempt)

    async def _record_permanent_failure(
        self, operation_id: str, processing_at: int, error: Exception
    ) -> None:
        await self._repository.fail_global_mute_unpin_operation(
            operation_id,
            processing_at,
            str(error),
            now=int(self._clock()),
        )

    async def _restore_global_mute_pins(self) -> None:
        now = int(self._clock())
        await self._repository.recover_expired_global_mute_unpin_operations(now=now)
        for operation in await self._repository.get_pending_global_mute_unpin_operations():
            self.schedule_global_mute_unpin(
                str(operation["operation_id"]),
                int(operation["next_attempt_at"]),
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

    def _unpin_job_id(self, operation_id: str) -> str:
        return f"{self.UNPIN_JOB_PREFIX}{operation_id}"


def _message_absent(error: TelegramBadRequest) -> bool:
    message = str(error).lower()
    return "message to unpin not found" in message or "message is not pinned" in message
