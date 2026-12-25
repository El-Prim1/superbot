import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Callable, Literal

from domain.group.convene import chunk_recipients, create_snapshot, select_recipients
from domain.group.models import ConveneRecipients, ConveneSnapshot, ConveneUser
from services.group.ports import ConveneParticipantsPort, ConveneStatePort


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
    ) -> None:
        self._state = state
        self._participants = participants
        self._clock = clock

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
            rows = await self._participants.get_users_for_chat(chat_id)
            dm_user_ids = set(await self._participants.get_dm_user_ids())
            users = tuple(
                _to_convene_user(row, dm_user_ids=dm_user_ids, now=now)
                for row in rows
            )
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

    async def dm_recipients(
        self,
        preparation: ConvenePreparation,
    ) -> tuple[ConveneUser, ...]:
        if not await self.is_run_active(preparation):
            return ()
        return preparation.recipients.dm_users

    async def finalize_convene(self, preparation: ConvenePreparation) -> str:
        return await self._state.finalize_convene(
            preparation.chat_id,
            preparation.run_id,
        )


def _to_convene_user(
    row: Mapping[str, object],
    *,
    dm_user_ids: set[int],
    now: int,
) -> ConveneUser:
    user_id = row["user_id"]
    if not isinstance(user_id, int):
        raise ValueError(f"Invalid Convene user_id: {user_id!r}")

    if "is_muted" in row:
        is_muted = row["is_muted"]
        if not isinstance(is_muted, bool):
            raise ValueError(f"Invalid Convene mute status: {is_muted!r}")
    else:
        muted_until = row.get("muted_until", 0)
        if not isinstance(muted_until, int):
            raise ValueError(f"Invalid muted_until value: {muted_until!r}")
        is_muted = muted_until > now

    return ConveneUser(
        user_id=user_id,
        username=_optional_str(row.get("username")),
        first_name=_optional_str(row.get("first_name")),
        mode=row["mode"],  # type: ignore[arg-type]
        is_muted=is_muted,
        dm_allowed=user_id in dm_user_ids,
    )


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
