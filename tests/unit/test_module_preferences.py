import pytest

from services.module_preferences.service import UserModulePreferenceService


class FakeRepository:
    def __init__(self, active_module: str = "zovbot") -> None:
        self.active_module = active_module
        self.saved: tuple[int, str] | None = None

    async def get_active_module(self, user_id: int) -> str:
        return self.active_module

    async def set_active_module(self, user_id: int, active_module: str) -> None:
        self.saved = (user_id, active_module)


async def test_service_returns_supported_active_module():
    service = UserModulePreferenceService(FakeRepository("mafia"))

    assert await service.get_active_module(42) == "mafia"


async def test_service_rejects_unknown_persisted_active_module():
    service = UserModulePreferenceService(FakeRepository("unknown"))

    with pytest.raises(RuntimeError, match="Unsupported active module persisted"):
        await service.get_active_module(42)


async def test_service_persists_active_module():
    repository = FakeRepository()
    service = UserModulePreferenceService(repository)

    await service.set_active_module(42, "mafia")

    assert repository.saved == (42, "mafia")
