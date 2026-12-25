import time
from dataclasses import dataclass

from domain.mute.rules import is_user_muted
from services.mute.ports import MuteRepositoryPort


MUTE_DURATION_SECONDS = 60 * 60


@dataclass(frozen=True, slots=True)
class MuteService:
    repository: MuteRepositoryPort

    async def set_per_chat_mute(
        self,
        chat_id: int,
        user_id: int,
        *,
        now: int | None = None,
    ) -> int:
        muted_until = _now(now) + MUTE_DURATION_SECONDS
        await self.repository.set_mute(chat_id, user_id, muted_until)
        return muted_until

    async def get_per_chat_mute(self, chat_id: int, user_id: int) -> int:
        return await self.repository.get_mute(chat_id, user_id)

    async def clear_per_chat_mute(self, chat_id: int, user_id: int) -> None:
        await self.repository.clear_mute(chat_id, user_id)

    async def set_global_mute(
        self,
        user_id: int,
        *,
        now: int | None = None,
    ) -> int:
        muted_until = _now(now) + MUTE_DURATION_SECONDS
        await self.repository.set_global_mute(user_id, muted_until)
        return muted_until

    async def get_global_mute(self, user_id: int) -> int:
        return await self.repository.get_global_mute(user_id)

    async def clear_global_mute(self, user_id: int) -> None:
        await self.repository.clear_global_mute(user_id)

    async def exclude_chat_from_global_mute(
        self,
        user_id: int,
        chat_id: int,
    ) -> None:
        await self.repository.clear_global_mute_for_chat(user_id, chat_id)

    async def remove_global_mute_exception(
        self,
        user_id: int,
        chat_id: int,
    ) -> None:
        await self.repository.remove_global_mute_for_chat(user_id, chat_id)

    async def is_muted(
        self,
        chat_id: int,
        user_id: int,
        *,
        now: int | None = None,
    ) -> bool:
        current_time = _now(now)
        per_chat_until = await self.repository.get_mute(chat_id, user_id)
        global_until = await self.repository.get_global_mute(user_id)
        global_exempted = await self.repository.is_global_mute_cleared_for_chat(
            user_id,
            chat_id,
        )
        return is_user_muted(
            per_chat_muted_until=per_chat_until,
            global_muted_until=global_until,
            global_exempted=global_exempted,
            now=current_time,
        )


def _now(value: int | None) -> int:
    return int(time.time()) if value is None else value
