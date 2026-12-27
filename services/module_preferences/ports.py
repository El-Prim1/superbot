from typing import Literal, Protocol


ActiveModule = Literal["zovbot", "mafia"]


class UserModulePreferenceRepositoryPort(Protocol):
    async def get_active_module(self, user_id: int) -> str: ...

    async def set_active_module(self, user_id: int, active_module: str) -> None: ...
