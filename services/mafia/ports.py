from dataclasses import dataclass
from typing import Protocol

from domain.mafia.models import AdvocateSummary


@dataclass(frozen=True, slots=True)
class AdvocateSessionKey:
    bot_id: int
    chat_id: int
    user_id: int
    thread_id: int | None = None
    business_connection_id: str | None = None
    destiny: str = "default"


@dataclass(frozen=True, slots=True)
class AdvocateSession:
    players: tuple[str, ...] = ()
    all_excluded: tuple[str, ...] = ()


class AdvocateSessionPort(Protocol):
    async def get_session(
        self,
        session_key: AdvocateSessionKey,
    ) -> AdvocateSession | None: ...

    async def save_session(
        self,
        session_key: AdvocateSessionKey,
        session: AdvocateSession,
    ) -> None: ...


class AdvocateResponsePort(Protocol):
    async def publish(
        self,
        session_key: AdvocateSessionKey,
        summary: AdvocateSummary,
    ) -> None: ...
