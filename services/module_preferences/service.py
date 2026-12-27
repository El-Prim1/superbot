from dataclasses import dataclass

from services.module_preferences.ports import (
    ActiveModule,
    UserModulePreferenceRepositoryPort,
)


@dataclass(frozen=True, slots=True)
class UserModulePreferenceService:
    repository: UserModulePreferenceRepositoryPort

    async def get_active_module(self, user_id: int) -> ActiveModule:
        active_module = await self.repository.get_active_module(user_id)
        if active_module == "zovbot":
            return "zovbot"
        if active_module == "mafia":
            return "mafia"
        raise RuntimeError(
            f"Unsupported active module persisted for user {user_id}: "
            f"{active_module!r}"
        )

    async def set_active_module(
        self,
        user_id: int,
        active_module: ActiveModule,
    ) -> None:
        if active_module not in {"zovbot", "mafia"}:
            raise ValueError(f"Unsupported active module: {active_module!r}")
        await self.repository.set_active_module(user_id, active_module)
