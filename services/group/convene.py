import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Callable, Literal

from domain.group.convene import chunk_recipients, create_snapshot, select_recipients
from domain.group.models import ConveneRecipients, ConveneSnapshot, ConveneUser
from services.group.ports import (
    ConveneMutePort,
    ConveneParticipantsPort,
    ConveneStatePort,
)


logger = logging.getLogger(__name__)
CONVENE_COOLDOWN_SECONDS = 60
ConveneStartStatus = Literal["started", "already_active", "cooldown"]


@dataclass(frozen=True, slots=True)
class ConvenePreparation:
    chat_id: int
    run_id: str
    reason: str | None
    snapshot: ConveneSnapshot
    recipients: ConveneRecipients
    group_chunks: tuple[tuple[ConveneUser, ...], ...]


@dataclass(frozen=True, slots=True)
class ConveneStartResult:
    status: ConveneStartStatus
    preparation: ConvenePreparation | None = None
    remaining: int | None = None
    run_id: str | None = None


class ConveneService:
    def __init__(
        self,
        state: ConveneStatePort,
        participants: ConveneParticipantsPort,
        *,
        clock: Callable[[], float] = time.time,
        mute: ConveneMutePort | None = None,
    ) -> None:
        self._state = state
        self._participants = participants
        self._clock = clock
        self._mute = mute

    async def start_convene(
        self,
        chat_id: int,
        reason: str | None = None,
    ) -> ConveneStartResult:
        now = int(self._clock())
        result = await self._state.try_start_convene(
            chat_id,
            now=now,
            cooldown_seconds=CONVENE_COOLDOWN_SECONDS,
        )
        status = result.get("status")
        if status == "already_active":
            return ConveneStartResult(
                status="already_active",
                run_id=_optional_str(result.get("run_id")),
            )
        if status == "cooldown":
            return ConveneStartResult(
                status="cooldown",
                remaining=_optional_int(result.get("remaining")),
            )
        if status != "started":
            raise ValueError(f"Unsupported Convene start status: {status!r}")

        run_id = _required_str(result.get("run_id"), "run_id")
        try:
            users = await self._load_users(chat_id, now)
            snapshot = create_snapshot(chat_id, users)
            recipients = select_recipients(snapshot.users)
            return ConveneStartResult(
                status="started",
                run_id=run_id,
                preparation=ConvenePreparation(
                    chat_id=chat_id,
                    run_id=run_id,
                    reason=reason,
                    snapshot=snapshot,
                    recipients=recipients,
                    group_chunks=chunk_recipients(recipients.group_users),
                ),
            )
        except BaseException:
            try:
                await self._state.finalize_convene(chat_id, run_id)
            except Exception:
                logger.exception(
                    "Failed to finalize Convene after preparation failure: chat_id=%s run_id=%s",
                    chat_id,
                    run_id,
                )
            raise

    async def stop_convene(self, chat_id: int) -> str:
        return await self._state.stop_convene(chat_id)

    async def is_run_active(self, preparation: ConvenePreparation) -> bool:
        state = await self._state.get_convene_state(preparation.chat_id)
        return bool(
            state
            and state.get("active") is True
            and state.get("stopped") is not True
            and state.get("run_id") == preparation.run_id
        )

    async def is_run_stopped(self, preparation: ConvenePreparation) -> bool:
        state = await self._state.get_convene_state(preparation.chat_id)
        return bool(
            state
            and state.get("run_id") == preparation.run_id
            and state.get("stopped") is True
        )

    async def dm_recipients(
        self,
        preparation: ConvenePreparation,
    ) -> tuple[ConveneUser, ...]:
        if not await self.is_run_active(preparation):
            return ()
        return preparation.recipients.dm_users

    async def refresh_dm_recipients(
        self,
        preparation: ConvenePreparation,
    ) -> tuple[ConveneUser, ...]:
        users = await self._load_users(preparation.chat_id, int(self._clock()))
        return select_recipients(users).dm_users

    async def finalize_convene(self, preparation: ConvenePreparation) -> str:
        return await self._state.finalize_convene(
            preparation.chat_id,
            preparation.run_id,
        )

    async def _load_users(
        self,
        chat_id: int,
        now: int,
    ) -> tuple[ConveneUser, ...]:
        rows = await self._participants.get_users_for_chat(chat_id)
        dm_user_ids = set(await self._participants.get_dm_user_ids())
        users = []
        for row in rows:
            user_id = row["user_id"]
            if self._mute is None:
                is_muted = _legacy_mute_status(row, now)
            else:
                if not isinstance(user_id, int):
                    raise ValueError(f"Invalid Convene user_id: {user_id!r}")
                is_muted = await self._mute.is_muted(chat_id, user_id, now=now)
            users.append(
                _to_convene_user(
                    row,
                    dm_user_ids=dm_user_ids,
                    is_muted=is_muted,
                )
            )
        return tuple(users)


def _to_convene_user(
    row: Mapping[str, object],
    *,
    dm_user_ids: set[int],
    is_muted: bool,
) -> ConveneUser:
    user_id = row["user_id"]
    if not isinstance(user_id, int):
        raise ValueError(f"Invalid Convene user_id: {user_id!r}")

    return ConveneUser(
        user_id=user_id,
        username=_optional_str(row.get("username")),
        first_name=_optional_str(row.get("first_name")),
        mode=row["mode"],  # type: ignore[arg-type]
        is_muted=is_muted,
        dm_allowed=user_id in dm_user_ids,
    )


def _legacy_mute_status(row: Mapping[str, object], now: int) -> bool:
    if "is_muted" in row:
        is_muted = row["is_muted"]
        if not isinstance(is_muted, bool):
            raise ValueError(f"Invalid Convene mute status: {is_muted!r}")
        return is_muted
    muted_until = row.get("muted_until", 0)
    if not isinstance(muted_until, int):
        raise ValueError(f"Invalid muted_until value: {muted_until!r}")
    return muted_until > now


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Expected string value, got {value!r}")
    return value


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int):
        raise ValueError(f"Expected integer value, got {value!r}")
    return value


def _required_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"Missing or invalid Convene {field_name}")
    return value
