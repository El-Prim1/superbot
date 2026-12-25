from collections.abc import Mapping, Sequence
from typing import Protocol

from domain.group.models import ConveneUser


class ConveneStatePort(Protocol):
    async def try_start_convene(
        self,
        chat_id: int,
        *,
        now: int,
        cooldown_seconds: int,
    ) -> Mapping[str, object]: ...

    async def get_convene_state(
        self,
        chat_id: int,
    ) -> Mapping[str, object] | None: ...

    async def stop_convene(self, chat_id: int) -> str: ...

    async def finalize_convene(self, chat_id: int, run_id: str) -> str: ...


class ConveneParticipantsPort(Protocol):
    async def get_users_for_chat(
        self,
        chat_id: int,
    ) -> Sequence[Mapping[str, object]]: ...

    async def get_dm_user_ids(self) -> Sequence[int]: ...


class ConveneTelegramPort(Protocol):
    async def send_group_chunk(
        self,
        chat_id: int,
        reason: str | None,
        users: tuple[ConveneUser, ...],
    ) -> object: ...
