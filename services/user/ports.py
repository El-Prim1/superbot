from collections.abc import Mapping, Sequence
from typing import Protocol


class UserSettingsRepositoryPort(Protocol):
    async def add_dm_user(self, user_id: int) -> None: ...

    async def get_user_chats(self, user_id: int) -> Sequence[Mapping[str, object]]: ...

    async def remove_user(self, chat_id: int, user_id: int) -> None: ...

    async def set_user_mode(self, chat_id: int, user_id: int, mode: str) -> None: ...


class UserTelegramReadPort(Protocol):
    async def get_chat_title(self, chat_id: int) -> str: ...

    async def get_member_status(self, chat_id: int, user_id: int) -> str | None: ...

    async def send_message(self, chat_id: int, text: str) -> object: ...

    async def pin_chat_message(
        self,
        chat_id: int,
        message_id: int,
        *,
        disable_notification: bool,
    ) -> None: ...

    async def unpin_chat_message(self, chat_id: int, message_id: int) -> None: ...


class UserMutePinRepositoryPort(Protocol):
    async def set_global_mute_pin(
        self,
        user_id: int,
        chat_id: int,
        message_id: int,
        muted_until: int,
    ) -> None: ...

    async def get_global_mute_pin(self, user_id: int) -> dict | None: ...

    async def delete_global_mute_pin(self, user_id: int) -> None: ...


class GlobalMuteSchedulerPort(Protocol):
    def schedule_global_mute_unpin(
        self,
        user_id: int,
        chat_id: int,
        message_id: int,
        muted_until: int,
    ) -> None: ...

    def cancel_global_mute_unpin(self, user_id: int) -> None: ...
