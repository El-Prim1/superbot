from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, Update

from services.module_preferences.ports import ActiveModule
from services.module_preferences.service import UserModulePreferenceService


SYSTEM_SELECTOR_CALLBACK_PREFIX = "system:select:"
ROUTING_SNAPSHOT_KEY = "routing_snapshot"


class CallbackOwner(str, Enum):
    SYSTEM = "system"
    ZOVBOT = "zovbot"
    MAFIA = "mafia"
    UNKNOWN = "unknown"


_ZOVBOT_CALLBACK_PREFIXES = ("menu:", "mode:", "mute:")
_MAFIA_CALLBACK_PREFIXES = (
    "role:",
    "num:",
    "select_role:",
    "select_tmpl:",
)
_ZOVBOT_CALLBACKS = frozenset({"global_mute"})
_MAFIA_CALLBACKS = frozenset(
    {
        "__advocate_debounce_flush__",
        "advocate_help",
        "advocate_reset",
        "back_main_menu",
        "dump_list_ready",
        "dump_list_reset",
        "dummy_reveal",
        "list_ready",
        "make_list",
        "navigation_back",
    }
)


def classify_callback_data(callback_data: str | None) -> CallbackOwner:
    if callback_data is None:
        return CallbackOwner.UNKNOWN
    if callback_data.startswith(SYSTEM_SELECTOR_CALLBACK_PREFIX):
        return CallbackOwner.SYSTEM
    if callback_data in _ZOVBOT_CALLBACKS or callback_data.startswith(
        _ZOVBOT_CALLBACK_PREFIXES
    ):
        return CallbackOwner.ZOVBOT
    if callback_data in _MAFIA_CALLBACKS or callback_data.startswith(
        _MAFIA_CALLBACK_PREFIXES
    ):
        return CallbackOwner.MAFIA
    return CallbackOwner.UNKNOWN


@dataclass(frozen=True, slots=True)
class ModuleRoutingSnapshot:
    user_id: int
    active_module: ActiveModule


class ModuleRoutingSnapshotMiddleware(BaseMiddleware):
    """Adds one immutable private-module preference snapshot to update data."""

    def __init__(self, preferences: UserModulePreferenceService) -> None:
        self._preferences = preferences

    async def __call__(
        self,
        handler: Callable[
            [TelegramObject, dict[str, Any]],
            Awaitable[Any],
        ],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, Update):
            raise TypeError("ModuleRoutingSnapshotMiddleware requires Update events")

        user_id = self._private_user_id(event)
        snapshot = None
        if user_id is not None:
            snapshot = ModuleRoutingSnapshot(
                user_id=user_id,
                active_module=await self._preferences.get_active_module(user_id),
            )

        data[ROUTING_SNAPSHOT_KEY] = snapshot
        return await handler(event, data)

    @staticmethod
    def _private_user_id(update: Update) -> int | None:
        for field_name in (
            "message",
            "edited_message",
            "business_message",
            "edited_business_message",
            "guest_message",
        ):
            message = getattr(update, field_name, None)
            if (
                isinstance(message, Message)
                and message.chat.type == "private"
                and message.from_user is not None
            ):
                return message.from_user.id

        callback = update.callback_query
        if (
            isinstance(callback, CallbackQuery)
            and callback.message is not None
            and callback.message.chat.type == "private"
        ):
            return callback.from_user.id
        return None
