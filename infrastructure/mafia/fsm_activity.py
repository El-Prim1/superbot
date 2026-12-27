import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import BaseStorage, StorageKey

from infrastructure.mafia.lifecycle import MafiaFsmLifecycle


logger = logging.getLogger(__name__)

MAFIA_FSM_TTL_SECONDS = 24 * 60 * 60
MAFIA_FSM_CLEANUP_INTERVAL_SECONDS = 60
MAFIA_FSM_STATE_GROUPS = frozenset(
    {"RevealState", "CreateList", "AdvocateState"}
)


def is_mafia_fsm_state(state: str | None) -> bool:
    if state is None:
        return False
    state_group, separator, _ = state.partition(":")
    return bool(separator) and state_group in MAFIA_FSM_STATE_GROUPS


@dataclass(slots=True)
class _SessionLock:
    lock: asyncio.Lock
    users: int = 0


class MafiaSessionActivityRegistry:
    """Tracks Mafia sessions and serializes their middleware/cleanup operations."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last_activity: dict[StorageKey, float] = {}
        self._in_flight_events: dict[StorageKey, int] = {}
        self._session_ids: dict[StorageKey, str] = {}
        self._session_locks: dict[StorageKey, _SessionLock] = {}

    def touch(self, key: StorageKey, *, at: float | None = None) -> None:
        self._last_activity[key] = self._clock() if at is None else at
        self._session_ids.setdefault(key, uuid4().hex)

    def last_activity(self, key: StorageKey) -> float | None:
        return self._last_activity.get(key)

    def snapshot(self) -> tuple[tuple[StorageKey, float], ...]:
        return tuple(self._last_activity.items())

    def remove(
        self,
        key: StorageKey,
        *,
        session_id: str | None = None,
    ) -> bool:
        if (
            session_id is not None
            and self._session_ids.get(key) != session_id
        ):
            return False
        self._last_activity.pop(key, None)
        self._session_ids.pop(key, None)
        return True

    def session_id(self, key: StorageKey) -> str:
        return self._session_ids.setdefault(key, uuid4().hex)

    def begin_event(self, key: StorageKey) -> None:
        self._in_flight_events[key] = self._in_flight_events.get(key, 0) + 1

    def end_event(self, key: StorageKey) -> None:
        count = self._in_flight_events.get(key)
        if count is None:
            raise RuntimeError("Mafia FSM event reservation was not registered")
        if count == 1:
            del self._in_flight_events[key]
        else:
            self._in_flight_events[key] = count - 1

    def has_in_flight_event(self, key: StorageKey) -> bool:
        return self._in_flight_events.get(key, 0) > 0

    @asynccontextmanager
    async def session_lock(self, key: StorageKey) -> AsyncIterator[None]:
        entry = self._session_locks.get(key)
        if entry is None:
            entry = _SessionLock(lock=asyncio.Lock())
            self._session_locks[key] = entry
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0 and not entry.lock.locked():
                if self._session_locks.get(key) is entry:
                    del self._session_locks[key]


class MafiaFsmCleanupWorker:
    """Requires the same registry as outer middleware on all Mafia FSM routes."""

    def __init__(
        self,
        storage: BaseStorage,
        activity: MafiaSessionActivityRegistry,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        lifecycle: MafiaFsmLifecycle | None = None,
    ) -> None:
        self._storage = storage
        self._activity = activity
        self._clock = clock
        self._sleep = sleep
        self._task: asyncio.Task[None] | None = None
        self._stop_requested = asyncio.Event()
        if lifecycle is not None:
            lifecycle.register_shutdown_callback(self.stop)

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def cleanup_once(self) -> int:
        removed = 0
        for key, _ in self._activity.snapshot():
            session_id = self._activity.session_id(key)
            try:
                async with self._activity.session_lock(key):
                    if self._activity.has_in_flight_event(key):
                        continue
                    last_activity = self._activity.last_activity(key)
                    if last_activity is None:
                        continue
                    if self._clock() - last_activity <= MAFIA_FSM_TTL_SECONDS:
                        continue

                    context = FSMContext(self._storage, key)
                    current_state = await context.get_state()
                    if self._activity.has_in_flight_event(key):
                        continue
                    last_activity = self._activity.last_activity(key)
                    if last_activity is None:
                        continue
                    if self._clock() - last_activity <= MAFIA_FSM_TTL_SECONDS:
                        continue

                    if not is_mafia_fsm_state(current_state):
                        if self._activity.remove(key, session_id=session_id):
                            removed += 1
                        continue

                    if self._activity.has_in_flight_event(key):
                        continue
                    current_data = deepcopy(await context.get_data())
                    if self._activity.has_in_flight_event(key):
                        continue
                    last_activity = self._activity.last_activity(key)
                    if last_activity is None:
                        continue
                    if self._clock() - last_activity <= MAFIA_FSM_TTL_SECONDS:
                        continue

                    try:
                        await context.clear()
                    except BaseException as clear_error:
                        try:
                            await self._restore_context(
                                context,
                                current_state,
                                current_data,
                            )
                        except BaseException as restore_error:
                            raise BaseExceptionGroup(
                                "Mafia FSM cleanup and restoration failed",
                                [clear_error, restore_error],
                            )
                        raise

                    if self._activity.has_in_flight_event(key):
                        await self._restore_context(
                            context,
                            current_state,
                            current_data,
                        )
                        continue

                    if not self._activity.remove(key, session_id=session_id):
                        continue
                    removed += 1
            except Exception:
                logger.exception(
                    "Mafia FSM cleanup failed for session_id=%s",
                    session_id,
                )
        return removed

    @staticmethod
    async def _restore_context(
        context: FSMContext,
        state: str | None,
        data: dict[str, Any],
    ) -> None:
        await context.set_state(state)
        await context.set_data(data)

    async def run(self) -> None:
        while await self._wait_for_next_run():
            cleanup_task = asyncio.create_task(
                self.cleanup_once(),
                name="mafia-fsm-cleanup-once",
            )
            try:
                await asyncio.shield(cleanup_task)
            except asyncio.CancelledError:
                await cleanup_task
                raise

    async def _wait_for_next_run(self) -> bool:
        sleep_task = asyncio.create_task(
            self._sleep(MAFIA_FSM_CLEANUP_INTERVAL_SECONDS)
        )
        stop_task = asyncio.create_task(self._stop_requested.wait())
        tasks = (sleep_task, stop_task)
        try:
            done, _ = await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if stop_task in done:
                if sleep_task in done:
                    await sleep_task
                return False
            await sleep_task
            return not self._stop_requested.is_set()
        finally:
            pending = [task for task in tasks if not task.done()]
            for task in pending:
                task.cancel()
            results = await asyncio.gather(*pending, return_exceptions=True)
            failures = [
                result
                for result in results
                if isinstance(result, BaseException)
                and not isinstance(result, asyncio.CancelledError)
            ]
            if failures:
                raise BaseExceptionGroup(
                    "Mafia FSM worker interval tasks failed",
                    failures,
                )

    def start(self) -> None:
        if self._task is not None:
            raise RuntimeError("Mafia FSM cleanup worker has already been started")
        self._stop_requested.clear()
        self._task = asyncio.create_task(
            self.run(),
            name="mafia-fsm-ttl-cleanup",
        )

    async def stop(self) -> None:
        task = self._task
        if task is None:
            return
        self._stop_requested.set()
        try:
            await task
        finally:
            if self._task is task:
                self._task = None
