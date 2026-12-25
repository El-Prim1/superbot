from dataclasses import dataclass, field

import pytest

from domain.mute.rules import is_user_muted
from services.mute.service import MUTE_DURATION_SECONDS, MuteService


@dataclass
class FakeMuteRepository:
    per_chat: dict[tuple[int, int], int] = field(default_factory=dict)
    global_mutes: dict[int, int] = field(default_factory=dict)
    exceptions: set[tuple[int, int]] = field(default_factory=set)

    async def set_mute(self, chat_id, user_id, muted_until):
        self.per_chat[(chat_id, user_id)] = muted_until

    async def get_mute(self, chat_id, user_id):
        return self.per_chat.get((chat_id, user_id), 0)

    async def clear_mute(self, chat_id, user_id):
        self.per_chat[(chat_id, user_id)] = 0

    async def set_global_mute(self, user_id, muted_until):
        self.global_mutes[user_id] = muted_until
        self.exceptions = {
            pair for pair in self.exceptions if pair[0] != user_id
        }

    async def get_global_mute(self, user_id):
        return self.global_mutes.get(user_id, 0)

    async def clear_global_mute(self, user_id):
        self.global_mutes.pop(user_id, None)
        self.exceptions = {
            pair for pair in self.exceptions if pair[0] != user_id
        }

    async def clear_global_mute_for_chat(self, user_id, chat_id):
        self.exceptions.add((user_id, chat_id))

    async def remove_global_mute_for_chat(self, user_id, chat_id):
        self.exceptions.discard((user_id, chat_id))

    async def is_global_mute_cleared_for_chat(self, user_id, chat_id):
        return (user_id, chat_id) in self.exceptions


def test_domain_mute_rule_distinguishes_expiry_and_exception():
    assert is_user_muted(
        per_chat_muted_until=0,
        global_muted_until=2_000,
        global_exempted=False,
        now=1_000,
    ) is True
    assert is_user_muted(
        per_chat_muted_until=0,
        global_muted_until=2_000,
        global_exempted=True,
        now=1_000,
    ) is False
    assert is_user_muted(
        per_chat_muted_until=1_000,
        global_muted_until=1_000,
        global_exempted=False,
        now=1_000,
    ) is False


@pytest.fixture
def mute_service():
    repository = FakeMuteRepository()
    return MuteService(repository), repository


@pytest.mark.asyncio
async def test_per_chat_mute_install_get_expiry_and_clear(mute_service):
    service, repository = mute_service

    muted_until = await service.set_per_chat_mute(100, 42, now=1_000)

    assert muted_until == 1_000 + MUTE_DURATION_SECONDS
    assert await service.get_per_chat_mute(100, 42) == muted_until
    assert await service.is_muted(100, 42, now=muted_until) is False

    await service.clear_per_chat_mute(100, 42)
    assert await service.get_per_chat_mute(100, 42) == 0
    assert repository.per_chat[(100, 42)] == 0


@pytest.mark.asyncio
async def test_global_mute_applies_without_exception_and_clear_removes_it(mute_service):
    service, repository = mute_service

    muted_until = await service.set_global_mute(42, now=1_000)

    assert muted_until == 1_000 + MUTE_DURATION_SECONDS
    assert await service.is_muted(100, 42, now=1_001) is True
    await service.clear_global_mute(42)
    assert await service.get_global_mute(42) == 0
    assert repository.exceptions == set()
    assert await service.is_muted(100, 42, now=1_001) is False


@pytest.mark.asyncio
async def test_global_exception_can_be_added_removed_and_global_mute_reapplied(
    mute_service,
):
    service, repository = mute_service
    await service.set_global_mute(42, now=1_000)

    await service.exclude_chat_from_global_mute(42, 100)
    assert await service.is_muted(100, 42, now=1_001) is False
    assert await service.is_muted(200, 42, now=1_001) is True

    await service.remove_global_mute_exception(42, 100)
    assert await service.is_muted(100, 42, now=1_001) is True

    await service.set_global_mute(42, now=2_000)
    assert repository.exceptions == set()
    assert await service.is_muted(100, 42, now=2_001) is True


@pytest.mark.asyncio
async def test_per_chat_and_global_mute_are_independent_and_combined(mute_service):
    service, _ = mute_service
    await service.set_per_chat_mute(100, 42, now=1_000)
    await service.set_global_mute(42, now=1_000)

    await service.exclude_chat_from_global_mute(42, 100)
    assert await service.is_muted(100, 42, now=1_001) is True
    assert await service.is_muted(200, 42, now=1_001) is True

    await service.clear_per_chat_mute(100, 42)
    assert await service.is_muted(100, 42, now=1_001) is False
    assert await service.is_muted(200, 42, now=1_001) is True


@pytest.mark.asyncio
async def test_missing_mute_records_are_not_muted(mute_service):
    service, _ = mute_service

    assert await service.get_per_chat_mute(100, 42) == 0
    assert await service.get_global_mute(42) == 0
    assert await service.is_muted(100, 42, now=1_000) is False
