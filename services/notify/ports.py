from collections.abc import Sequence
from typing import Protocol


class NotifyAllowlistPort(Protocol):
    async def get_dm_user_ids(self) -> Sequence[int]: ...


class NotifyTelegramPort(Protocol):
    async def send_dm(
        self,
        user_id: int,
        chat_id: int,
        text: str,
    ) -> object: ...
