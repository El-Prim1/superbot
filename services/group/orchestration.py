import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from services.group.convene import (
    ConvenePreparation,
    ConveneService,
    ConveneStartResult,
)
from services.notify.service import NotifyResult, NotifyService


logger = logging.getLogger(__name__)
GROUP_CHUNK_DELAY_MIN_SECONDS = 1.0
GROUP_CHUNK_DELAY_MAX_SECONDS = 2.0
CONVENE_STOPPED_TEXT = "Созыв остановлен"
CONVENE_EMPTY_TEXT = (
    "Некого звать: у всех включена пауза или режим «Только в личных сообщениях»"
)


@dataclass(frozen=True, slots=True)
class ConveneRunResult:
    start: ConveneStartResult
    stopped: bool = False
    notify_result: NotifyResult | None = None
    finalize_status: str | None = None


class ConveneOrchestrator:
    def __init__(
        self,
        convene: ConveneService,
        telegram,
        notify: NotifyService,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        chunk_delay: Callable[[], float] = lambda: random.uniform(
            GROUP_CHUNK_DELAY_MIN_SECONDS,
            GROUP_CHUNK_DELAY_MAX_SECONDS,
        ),
    ) -> None:
        self._convene = convene
        self._telegram = telegram
        self._notify = notify
        self._sleep = sleep
        self._chunk_delay = chunk_delay

    async def stop_convene(self, chat_id: int) -> str:
        return await self._convene.stop_convene(chat_id)

    async def run_convene(
        self,
        chat_id: int,
        chat_title: str,
        reason: str | None = None,
    ) -> ConveneRunResult:
        start = await self._convene.start_convene(chat_id, reason)
        if start.status != "started" or start.preparation is None:
            return ConveneRunResult(start=start)

        preparation = start.preparation
        stopped = False
        notify_result: NotifyResult | None = None
        finalize_status: str | None = None
        primary_error: BaseException | None = None

        try:
            if preparation.group_chunks:
                for index, chunk in enumerate(preparation.group_chunks):
                    if not await self._convene.is_run_active(preparation):
                        stopped = await self._announce_stop_if_requested(preparation)
                        break

                    sent = await self._telegram.send_group_chunk(
                        chat_id,
                        preparation.reason,
                        chunk,
                        should_continue=lambda: self._convene.is_run_active(preparation),
                    )
                    if sent is None:
                        stopped = await self._announce_stop_if_requested(preparation)
                        break

                    if not await self._convene.is_run_active(preparation):
                        stopped = await self._announce_stop_if_requested(preparation)
                        break

                    if index < len(preparation.group_chunks) - 1:
                        await self._sleep(self._chunk_delay())
                        if not await self._convene.is_run_active(preparation):
                            stopped = await self._announce_stop_if_requested(
                                preparation
                            )
                            break
            else:
                await self._telegram.send_group_notice(chat_id, CONVENE_EMPTY_TEXT)
                if not await self._convene.is_run_active(preparation):
                    stopped = await self._announce_stop_if_requested(preparation)

            if not stopped and await self._convene.is_run_active(preparation):
                dm_users = await self._convene.refresh_dm_recipients(preparation)
                if await self._convene.is_run_active(preparation):
                    notify_result = await self._notify.send_dm(
                        chat_id,
                        chat_title,
                        preparation.reason,
                        tuple(user.user_id for user in dm_users),
                    )
                else:
                    stopped = await self._announce_stop_if_requested(preparation)
            elif not stopped:
                stopped = await self._announce_stop_if_requested(preparation)
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            try:
                finalize_status = await self._convene.finalize_convene(preparation)
            except BaseException:
                if primary_error is None:
                    raise
                logger.exception(
                    "Failed to finalize Convene after an earlier failure: chat_id=%s run_id=%s",
                    preparation.chat_id,
                    preparation.run_id,
                )

        return ConveneRunResult(
            start=start,
            stopped=stopped,
            notify_result=notify_result,
            finalize_status=finalize_status,
        )

    async def _announce_stop_if_requested(
        self,
        preparation: ConvenePreparation,
    ) -> bool:
        if not await self._convene.is_run_stopped(preparation):
            return False
        await self._telegram.send_group_notice(
            preparation.chat_id,
            CONVENE_STOPPED_TEXT,
        )
        return True
