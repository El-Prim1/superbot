from dataclasses import dataclass, field

import pytest

from services.group.convene import ConveneService


@dataclass
class FakeState:
    start_result: dict = field(default_factory=lambda: {"status": "started", "run_id": "run-1"})
    state: dict | None = field(
        default_factory=lambda: {"active": True, "stopped": False, "run_id": "run-1"}
    )
    stopped: list[int] = field(default_factory=list)
    finalized: list[tuple[int, str]] = field(default_factory=list)

    async def try_start_convene(self, chat_id, *, now, cooldown_seconds):
        return self.start_result

    async def get_convene_state(self, chat_id):
        return self.state

    async def stop_convene(self, chat_id):
        self.stopped.append(chat_id)
        if self.state:
            self.state["stopped"] = True
        return "stopped"

    async def finalize_convene(self, chat_id, run_id):
        self.finalized.append((chat_id, run_id))
        return "finalized"


@dataclass
class FakeParticipants:
    rows: list[dict]
    dm_ids: list[int]
    fail: bool = False

    async def get_users_for_chat(self, chat_id):
        if self.fail:
            raise RuntimeError("participant lookup failed")
        return self.rows

    async def get_dm_user_ids(self):
        return self.dm_ids


def row(user_id, *, mode="both", muted_until=0, username=None, first_name="User"):
    return {
        "user_id": user_id,
        "username": username,
        "first_name": first_name,
        "mode": mode,
        "muted_until": muted_until,
    }


@pytest.fixture
def service_parts():
    state = FakeState()
    participants = FakeParticipants(
        rows=[
            row(1, username="one"),
            row(2, mode="dm_only"),
            row(3, mode="chat_only"),
            row(4, muted_until=2_000),
        ],
        dm_ids=[1, 2, 3],
    )
    return state, participants


@pytest.mark.asyncio
async def test_start_builds_snapshot_recipients_and_chunks(service_parts):
    state, participants = service_parts
    service = ConveneService(state, participants, clock=lambda: 1_000)

    result = await service.start_convene(100, reason="reason")

    assert result.status == "started"
    assert result.preparation is not None
    assert tuple(user.user_id for user in result.preparation.snapshot.users) == (1, 2, 3, 4)
    assert tuple(user.user_id for user in result.preparation.recipients.group_users) == (1, 3)
    assert tuple(user.user_id for user in result.preparation.recipients.dm_users) == (1, 2)
    assert result.preparation.group_chunks == ((result.preparation.recipients.group_users[0], result.preparation.recipients.group_users[1]),)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("start_result", "expected_status"),
    [
        ({"status": "already_active", "run_id": "other"}, "already_active"),
        ({"status": "cooldown", "remaining": 20}, "cooldown"),
    ],
)
async def test_start_returns_state_rejection_without_loading_participants(
    start_result, expected_status, service_parts
):
    state, participants = service_parts
    state.start_result = start_result
    service = ConveneService(state, participants, clock=lambda: 1_000)

    result = await service.start_convene(100)

    assert result.status == expected_status
    assert result.preparation is None


@pytest.mark.asyncio
async def test_empty_group_recipients_do_not_remove_dm_candidates():
    state = FakeState()
    participants = FakeParticipants(rows=[row(1, mode="dm_only")], dm_ids=[1])
    service = ConveneService(state, participants, clock=lambda: 1_000)

    result = await service.start_convene(100)

    assert result.preparation is not None
    assert result.preparation.group_chunks == ()
    assert tuple(user.user_id for user in result.preparation.recipients.dm_users) == (1,)


@pytest.mark.asyncio
async def test_stop_blocks_new_chunks_and_dm_recipients(service_parts):
    state, participants = service_parts
    service = ConveneService(state, participants, clock=lambda: 1_000)
    result = await service.start_convene(100)
    preparation = result.preparation
    assert preparation is not None

    assert await service.is_run_active(preparation) is True
    await service.stop_convene(100)
    assert await service.is_run_active(preparation) is False
    assert await service.dm_recipients(preparation) == ()


@pytest.mark.asyncio
async def test_finalize_uses_preparation_run_id(service_parts):
    state, participants = service_parts
    service = ConveneService(state, participants, clock=lambda: 1_000)
    result = await service.start_convene(100)
    assert result.preparation is not None

    assert await service.finalize_convene(result.preparation) == "finalized"
    assert state.finalized == [(100, "run-1")]


@pytest.mark.asyncio
async def test_participant_failure_finalizes_and_preserves_original_exception():
    state = FakeState()
    participants = FakeParticipants(rows=[], dm_ids=[], fail=True)
    service = ConveneService(state, participants, clock=lambda: 1_000)

    with pytest.raises(RuntimeError, match="participant lookup failed"):
        await service.start_convene(100)

    assert state.finalized == [(100, "run-1")]


@pytest.mark.asyncio
async def test_finalize_failure_does_not_mask_participant_failure():
    class FailingFinalizeState(FakeState):
        async def finalize_convene(self, chat_id, run_id):
            raise RuntimeError("finalize failed")

    state = FailingFinalizeState()
    participants = FakeParticipants(rows=[], dm_ids=[], fail=True)
    service = ConveneService(state, participants, clock=lambda: 1_000)

    with pytest.raises(RuntimeError, match="participant lookup failed"):
        await service.start_convene(100)
