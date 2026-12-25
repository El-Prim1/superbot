import asyncio
import random
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from services.notify.ports import NotifyAllowlistPort, NotifyTelegramPort


DM_DELAY_MIN_SECONDS = 0.3
DM_DELAY_MAX_SECONDS = 0.8


@dataclass(frozen=True, slots=True)
class NotifyFailure:
    user_id: int
    error: Exception


@dataclass(frozen=True, slots=True)
class NotifyResult:
    sent_user_ids: tuple[int, ...]
    skipped_user_ids: tuple[int, ...]
    failures: tuple[NotifyFailure, ...]


class NotifyService:
    def __init__(
        self,
        allowlist: NotifyAllowlistPort,
        telegram: NotifyTelegramPort,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        delay: Callable[[], float] = lambda: random.uniform(
            DM_DELAY_MIN_SECONDS, DM_DELAY_MAX_SECONDS
        ),
    ) -> None:
        self._allowlist = allowlist
        self._telegram = telegram
        self._sleep = sleep
        self._delay = delay

    async def send_dm(
        self,
        chat_id: int,
        chat_title: str,
        reason: str | None,
        user_ids: Sequence[int],
    ) -> NotifyResult:
        allowed_ids = set(await self._allowlist.get_dm_user_ids())
        sent_user_ids: list[int] = []
        skipped_user_ids: list[int] = []
        failures: list[NotifyFailure] = []
        text = build_dm_text(chat_title, reason)

        for user_id in user_ids:
            if user_id not in allowed_ids:
                skipped_user_ids.append(user_id)
                continue

            try:
                await self._telegram.send_dm(user_id, chat_id, text)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failures.append(NotifyFailure(user_id=user_id, error=exc))
            else:
                sent_user_ids.append(user_id)

            await self._sleep(self._delay())

        return NotifyResult(
            sent_user_ids=tuple(sent_user_ids),
            skipped_user_ids=tuple(skipped_user_ids),
            failures=tuple(failures),
        )


def build_dm_text(chat_title: str, reason: str | None) -> str:
    if reason:
        return f"Тебя зовут в чате «{chat_title}»:\nПричина: {reason}"
    return f"Тебя зовут в чате «{chat_title}»"
