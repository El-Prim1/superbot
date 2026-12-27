import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from domain.mafia.advocate import (
    EMPTY_PLAYERS_TEXT,
    build_advocate_summary,
    filter_players_by_log,
    parse_initial_players,
)
from domain.mafia.models import AdvocateSummary
from services.mafia.ports import (
    AdvocateResponsePort,
    AdvocateSession,
    AdvocateSessionKey,
    AdvocateSessionPort,
)


BATCH_DEBOUNCE_DELAY = 0.8


@dataclass(frozen=True, slots=True)
class AdvocateGameLogUpdate:
    published: bool = False
    pending_token: object | None = None


class AdvocateService:
    def __init__(
        self,
        sessions: AdvocateSessionPort,
        responses: AdvocateResponsePort,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._sessions = sessions
        self._responses = responses
        self._sleep = sleep
        self._locks: dict[AdvocateSessionKey, asyncio.Lock] = {}
        self._pending: dict[AdvocateSessionKey, object] = {}
        self._last_published: dict[
            AdvocateSessionKey,
            tuple[tuple[str, ...], tuple[str, ...]],
        ] = {}
        self._locks_guard = asyncio.Lock()

    async def start_session(
        self,
        session_key: AdvocateSessionKey,
        raw_text: str,
    ) -> tuple[str, ...] | None:
        players = parse_initial_players(raw_text)
        if not players:
            return None

        lock = await self._session_lock(session_key)
        async with lock:
            await self._sessions.save_session(
                session_key,
                AdvocateSession(players=players),
            )
            self._pending.pop(session_key, None)
            self._last_published.pop(session_key, None)
        return players

    async def process_game_log(
        self,
        session_key: AdvocateSessionKey,
        log_text: str | None,
    ) -> bool:
        update = await self.apply_game_log(session_key, log_text)
        if update.pending_token is None:
            return update.published

        try:
            await self._sleep(BATCH_DEBOUNCE_DELAY)
            return await self.publish_pending(
                session_key,
                update.pending_token,
            )
        finally:
            await self.cancel_pending(session_key, update.pending_token)

    async def apply_game_log(
        self,
        session_key: AdvocateSessionKey,
        log_text: str | None,
    ) -> AdvocateGameLogUpdate:
        if not log_text:
            return AdvocateGameLogUpdate()

        lock = await self._session_lock(session_key)
        async with lock:
            session = await self._get_session(session_key)
            if not session.players:
                if session_key in self._pending:
                    return AdvocateGameLogUpdate()
                fingerprint = _fingerprint(session)
                if self._last_published.get(session_key) == fingerprint:
                    return AdvocateGameLogUpdate()
                await self._publish(
                    session_key,
                    _empty_players_summary(),
                    fingerprint,
                )
                return AdvocateGameLogUpdate(published=True)

            remaining, newly_excluded = filter_players_by_log(
                session.players,
                log_text,
            )
            if not newly_excluded:
                if session_key in self._pending:
                    return AdvocateGameLogUpdate()
                fingerprint = _fingerprint(session)
                if self._last_published.get(session_key) == fingerprint:
                    return AdvocateGameLogUpdate()
                await self._publish(
                    session_key,
                    build_advocate_summary(
                        session.players,
                        session.all_excluded,
                    ),
                    fingerprint,
                )
                return AdvocateGameLogUpdate(published=True)

            updated_session = AdvocateSession(
                players=remaining,
                all_excluded=session.all_excluded + newly_excluded,
            )
            await self._sessions.save_session(session_key, updated_session)
            token = object()
            self._pending[session_key] = token
            return AdvocateGameLogUpdate(pending_token=token)

    async def publish_pending(
        self,
        session_key: AdvocateSessionKey,
        token: object,
    ) -> bool:
        lock = await self._session_lock(session_key)
        try:
            async with lock:
                if self._pending.get(session_key) is not token:
                    return False
                latest_session = await self._get_session(session_key)
                await self._publish(
                    session_key,
                    build_advocate_summary(
                        latest_session.players,
                        latest_session.all_excluded,
                    ),
                    _fingerprint(latest_session),
                )
                return True
        finally:
            await self.cancel_pending(session_key, token)

    async def cancel_pending(
        self,
        session_key: AdvocateSessionKey,
        token: object | None = None,
    ) -> None:
        lock = await self._session_lock(session_key)
        async with lock:
            if token is None or self._pending.get(session_key) is token:
                self._pending.pop(session_key, None)

    async def reset_session(self, session_key: AdvocateSessionKey) -> None:
        lock = await self._session_lock(session_key)
        async with lock:
            self._pending.pop(session_key, None)
            self._last_published.pop(session_key, None)

    async def _get_session(
        self,
        session_key: AdvocateSessionKey,
    ) -> AdvocateSession:
        session = await self._sessions.get_session(session_key)
        return session if session is not None else AdvocateSession()

    async def _publish(
        self,
        session_key: AdvocateSessionKey,
        summary: AdvocateSummary,
        fingerprint: tuple[tuple[str, ...], tuple[str, ...]],
    ) -> None:
        await self._responses.publish(session_key, summary)
        self._last_published[session_key] = fingerprint

    async def _session_lock(
        self,
        session_key: AdvocateSessionKey,
    ) -> asyncio.Lock:
        async with self._locks_guard:
            lock = self._locks.get(session_key)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[session_key] = lock
            return lock


def _fingerprint(
    session: AdvocateSession,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return session.players, session.all_excluded


def _empty_players_summary() -> AdvocateSummary:
    return AdvocateSummary(
        kind="empty",
        players=(),
        excluded=(),
        text=EMPTY_PLAYERS_TEXT,
    )
