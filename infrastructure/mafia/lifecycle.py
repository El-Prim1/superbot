import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from aiogram.fsm.storage.base import BaseStorage, StorageKey
from aiogram.fsm.state import State


ShutdownCallback = Callable[[], Awaitable[None]]


class MafiaFsmLifecycle:
    """Stops Mafia background work before the FSM storage is closed."""

    def __init__(self) -> None:
        self._callbacks: list[ShutdownCallback] = []
        self._shutdown_task: asyncio.Task[None] | None = None

    def register_shutdown_callback(self, callback: ShutdownCallback) -> None:
        if self._shutdown_task is not None:
            raise RuntimeError("Mafia FSM lifecycle shutdown has already started")
        self._callbacks.append(callback)

    async def shutdown(self) -> None:
        if self._shutdown_task is None:
            self._shutdown_task = asyncio.create_task(
                self._run_shutdown_callbacks(),
                name="mafia-fsm-lifecycle-shutdown",
            )
        try:
            await asyncio.shield(self._shutdown_task)
        except asyncio.CancelledError:
            await self._shutdown_task
            raise

    async def _run_shutdown_callbacks(self) -> None:
        async def invoke(callback: ShutdownCallback) -> None:
            await callback()

        tasks = [
            asyncio.create_task(invoke(callback))
            for callback in self._callbacks
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        failures = [
            result for result in results if isinstance(result, BaseException)
        ]
        if failures:
            raise BaseExceptionGroup(
                "Mafia FSM background shutdown failed",
                failures,
            )


class MafiaFsmStorage(BaseStorage):
    """Runs Mafia task shutdown before delegating FSM storage closure."""

    def __init__(
        self,
        storage: BaseStorage,
        lifecycle: MafiaFsmLifecycle,
    ) -> None:
        self._storage = storage
        self._lifecycle = lifecycle
        self._close_lock = asyncio.Lock()
        self._closed = False

    async def close(self) -> None:
        async with self._close_lock:
            if self._closed:
                return

            errors: list[BaseException] = []
            try:
                await self._lifecycle.shutdown()
            except BaseException as error:
                errors.append(error)

            storage_closed = False
            try:
                await self._storage.close()
                storage_closed = True
            except BaseException as error:
                errors.append(error)
            finally:
                self._closed = storage_closed

            if len(errors) == 1:
                raise errors[0]
            if errors:
                raise BaseExceptionGroup(
                    "Mafia FSM lifecycle and storage shutdown failed",
                    errors,
                )

    async def get_state(self, key: StorageKey) -> str | None:
        return await self._storage.get_state(key)

    async def set_state(
        self,
        key: StorageKey,
        state: str | State | None = None,
    ) -> None:
        await self._storage.set_state(key, state)

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        return await self._storage.get_data(key)

    async def set_data(
        self,
        key: StorageKey,
        data: Mapping[str, Any],
    ) -> None:
        await self._storage.set_data(key, data)
