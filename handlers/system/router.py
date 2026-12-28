from typing import Any

from aiogram import F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.types import CallbackQuery, Message

from handlers.mafia.advocate import _INTERNAL_DEBOUNCE_CALLBACK
from handlers.module_routing import (
    SYSTEM_SELECTOR_CALLBACK_PREFIX,
    CallbackOwner,
    ModuleRoutingSnapshot,
    classify_callback_data,
)
from handlers.routing_context import ADVOCATE_INTERNAL_MARKER_KEY
from handlers.private.handlers import handle_start
from handlers.system.texts import (
    BUTTON_UNAVAILABLE_ALERT,
    INACTIVE_MODULE_ALERT,
    UNKNOWN_CALLBACK_ALERT,
)
from services.module_preferences.ports import ActiveModule
from services.module_preferences.service import UserModulePreferenceService
from services.user.settings import UserSettingsService


class _ActivePrivateMessage(BaseFilter):
    def __init__(self, module: ActiveModule) -> None:
        self._module = module

    async def __call__(
        self,
        message: Message,
        routing_snapshot: ModuleRoutingSnapshot | None = None,
    ) -> bool:
        return (
            message.chat.type == "private"
            and routing_snapshot is not None
            and routing_snapshot.active_module == self._module
        )


class _ActivePrivateCallback(BaseFilter):
    def __init__(
        self,
        module: ActiveModule,
        internal_marker: object,
    ) -> None:
        self._module = module
        self._internal_marker = internal_marker

    async def __call__(
        self,
        callback: CallbackQuery,
        routing_snapshot: ModuleRoutingSnapshot | None = None,
        **data: Any,
    ) -> bool:
        message = callback.message
        if message is None or message.chat.type != "private":
            return False

        if callback.data == _INTERNAL_DEBOUNCE_CALLBACK:
            return (
                self._module == "mafia"
                and data.get(ADVOCATE_INTERNAL_MARKER_KEY)
                is self._internal_marker
            )

        owner = classify_callback_data(callback.data)
        return (
            owner.value == self._module
            and routing_snapshot is not None
            and routing_snapshot.active_module == self._module
        )


class _SystemCallback(BaseFilter):
    def __init__(self, internal_marker: object) -> None:
        self._internal_marker = internal_marker

    async def __call__(
        self,
        callback: CallbackQuery,
        routing_snapshot: ModuleRoutingSnapshot | None = None,
        **data: Any,
    ) -> bool:
        if (
            callback.data == _INTERNAL_DEBOUNCE_CALLBACK
            and data.get(ADVOCATE_INTERNAL_MARKER_KEY)
            is self._internal_marker
        ):
            return False

        message = callback.message
        if message is None:
            return True
        if message.chat.type != "private":
            return False

        owner = classify_callback_data(callback.data)
        if callback.data == _INTERNAL_DEBOUNCE_CALLBACK:
            return True
        if owner in {CallbackOwner.SYSTEM, CallbackOwner.UNKNOWN}:
            return True
        return (
            routing_snapshot is None
            or owner.value != routing_snapshot.active_module
        )


async def _is_zovbot_private_callback(
    callback: CallbackQuery,
    routing_snapshot: ModuleRoutingSnapshot | None = None,
    **data: Any,
) -> bool:
    message = callback.message
    return (
        message is not None
        and message.chat.type == "private"
        and classify_callback_data(callback.data) is CallbackOwner.ZOVBOT
        and routing_snapshot is not None
        and routing_snapshot.active_module == "zovbot"
    )


def create_system_router(
    *,
    preferences: UserModulePreferenceService,
    settings: UserSettingsService,
    group_router: Router,
    private_router: Router,
    mafia_root_router: Router,
    internal_marker: object,
) -> Router:
    router = Router(name="system")

    @router.message(F.chat.type == "private", Command("start"))
    async def start(message: Message) -> None:
        await handle_start(message, settings)

    @router.callback_query(_SystemCallback(internal_marker))
    async def system_callback(
        callback: CallbackQuery,
        routing_snapshot: ModuleRoutingSnapshot | None = None,
    ) -> None:
        if callback.message is None:
            await callback.answer(BUTTON_UNAVAILABLE_ALERT, show_alert=True)
            return

        callback_data = callback.data or ""
        owner = classify_callback_data(callback_data)
        if callback_data == _INTERNAL_DEBOUNCE_CALLBACK:
            await callback.answer(UNKNOWN_CALLBACK_ALERT, show_alert=True)
            return

        if owner is CallbackOwner.SYSTEM:
            module = callback_data[len(SYSTEM_SELECTOR_CALLBACK_PREFIX):]
            if module not in {"zovbot", "mafia"}:
                await callback.answer(UNKNOWN_CALLBACK_ALERT, show_alert=True)
                return
            await preferences.set_active_module(
                callback.from_user.id,
                module,
            )
            await callback.answer()
            return

        if owner is CallbackOwner.UNKNOWN:
            await callback.answer(UNKNOWN_CALLBACK_ALERT, show_alert=True)
            return

        if routing_snapshot is None:
            await callback.answer(BUTTON_UNAVAILABLE_ALERT, show_alert=True)
            return

        await callback.answer(INACTIVE_MODULE_ALERT, show_alert=True)

    zovbot_private = Router(name="zovbot-private-gate")
    zovbot_private.message.filter(_ActivePrivateMessage("zovbot"))
    zovbot_private.callback_query.filter(_is_zovbot_private_callback)
    zovbot_private.include_router(private_router)

    mafia_gate = Router(name="mafia-gate")
    mafia_gate.message.filter(_ActivePrivateMessage("mafia"))
    mafia_gate.callback_query.filter(
        _ActivePrivateCallback("mafia", internal_marker)
    )
    mafia_gate.include_router(mafia_root_router)

    router.include_router(group_router)
    router.include_router(zovbot_private)
    router.include_router(mafia_gate)
    return router
