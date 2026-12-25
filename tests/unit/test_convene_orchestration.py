import asyncio
from dataclasses import dataclass, field

import pytest

from services.group.convene import ConveneService
from services.group.orchestration import ConveneOrchestrator
from services.notify.service import NotifyService


@dataclass
class FakeState:
    start_result: dict = field(default_factory=lambda: {"status": "started", "run_id": "run-1"})
    active: bool = True
    stopped: bool = False
    finalized: list[tuple[int, str]] = field(default_factory=list)

    async def try_start_convene(self, chat_id, *, now, cooldown_seconds):
        return self.start_result

    async def get_convene_state(self, chat_id):
        return {
            "active": self.active,
            "stopped": self.stopped,
            "run_id": "run-1",
        }

    async def stop_convene(self, chat_id):
        self.stopped = True
        return "stopped"

    async def finalize_convene(self, chat_id, run_id):
        self.finalized.append((chat_id, run_id))
        return "finalized"


@dataclass
class FakeParticipants:
    rows: list[dict]
    dm_ids: list[int]
    calls: int = 0
    on_refresh: object | None = None

    async def get_users_for_chat(self, chat_id):
        self.calls += 1
        if self.calls == 2 and self.on_refresh is not None:
            self.on_refresh()
        return self.rows

    async def get_dm_user_ids(self):
        return self.dm_ids


@dataclass
class FakeMute:
    muted: dict[int, bool] = field(default_factory=dict)

    async def is_muted(self, chat_id, user_id, *, now):
        return self.muted.get(user_id, False)


@dataclass
class FakeTelegram:
    state: FakeState
    chunks: list[tuple[int, ...]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    stop_during_retry: bool = False

    async def send_group_chunk(self, chat_id, reason, users, *, should_continue=None):
        if should_continue is not None:
            assert await should_continue() is True
        self.chunks.append(tuple(user.user_id for user in users))
        if self.stop_during_retry:
            self.state.stopped = True
            assert await should_continue() is False
            return None
        return "sent"

    async def send_group_notice(self, chat_id, text):
        self.notices.append(text)
        return "notice"


@dataclass
class FakeNotifyPort:
    calls: list[tuple[int, int, str]] = field(default_factory=list)

    async def send_dm(self, user_id, chat_id, text):
        self.calls.append((user_id, chat_id, text))
        return "sent"


def row(user_id, *, mode="both", first_name="User"):
    return {
        "user_id": user_id,
        "username": None,
        "first_name": first_name,
        "mode": mode,
        "muted_until": 0,
    }


def build_components(rows, *, muted=None, dm_ids=None, state=None, on_refresh=None):
    state = state or FakeState()
    participants = FakeParticipants(
        rows=rows,
        dm_ids=dm_ids if dm_ids is not None else [item["user_id"] for item in rows],
        on_refresh=on_refresh,
    )
    mute = FakeMute(muted or {})
    convene = ConveneService(
        state,
        participants,
        clock=lambda: 1_000,
        mute=mute,
    )
    telegram = FakeTelegram(state)
    notify_port = FakeNotifyPort()
    notify = NotifyService(
        FakeAllowlist(participants.dm_ids),
        notify_port,
        sleep=asyncio.sleep,
        delay=lambda: 0,
    )
    return state, participants, mute, convene, telegram, notify, notify_port


@dataclass
class FakeAllowlist:
    user_ids: list[int]

    async def get_dm_user_ids(self):
        return self.user_ids


@pytest.mark.asyncio
async def test_full_cycle_uses_snapshot_for_groups_and_fresh_data_for_dm():
    rows = [row(number) for number in range(1, 8)]
    state, participants, mute, convene, telegram, notify, notify_port = build_components(
        rows,
        muted={7: True},
    )

    def refresh():
        rows[1]["mode"] = "chat_only"
        mute.muted[3] = True

    participants.on_refresh = refresh
    delays = []

    async def sleep(seconds):
        delays.append(seconds)

    orchestrator = ConveneOrchestrator(
        convene,
        telegram,
        notify,
        sleep=sleep,
        chunk_delay=lambda: 1.5,
    )
    result = await orchestrator.run_convene(100, "Mafia", "Причина")

    assert result.stopped is False
    assert telegram.chunks == [(1, 2, 3, 4, 5), (6,)]
    assert delays == [1.5]
    assert [call[0] for call in notify_port.calls] == [1, 4, 5, 6]
    assert result.finalize_status == "finalized"
    assert state.finalized == [(100, "run-1")]


@pytest.mark.asyncio
async def test_active_or_cooldown_refusal_does_not_call_other_components():
    state = FakeState(start_result={"status": "cooldown", "remaining": 12})
    _, _, _, convene, telegram, notify, notify_port = build_components([], state=state)
    result = await ConveneOrchestrator(convene, telegram, notify).run_convene(
        100, "Mafia"
    )

    assert result.start.status == "cooldown"
    assert telegram.chunks == []
    assert telegram.notices == []
    assert notify_port.calls == []
    assert state.finalized == []


@pytest.mark.asyncio
async def test_stop_during_chunk_delay_prevents_next_chunk_and_dm():
    state, _, _, convene, telegram, notify, notify_port = build_components(
        [row(number) for number in range(1, 7)],
    )
    delays = []

    async def sleep(seconds):
        delays.append(seconds)
        state.stopped = True

    result = await ConveneOrchestrator(
        convene,
        telegram,
        notify,
        sleep=sleep,
        chunk_delay=lambda: 1.0,
    ).run_convene(100, "Mafia")

    assert result.stopped is True
    assert telegram.chunks == [(1, 2, 3, 4, 5)]
    assert telegram.notices == ["Созыв остановлен"]
    assert notify_port.calls == []
    assert delays == [1.0]


@pytest.mark.asyncio
async def test_stop_during_retry_callback_prevents_second_api_call_and_dm():
    state, _, _, convene, telegram, notify, notify_port = build_components(
        [row(1)],
    )
    telegram.stop_during_retry = True

    result = await ConveneOrchestrator(convene, telegram, notify).run_convene(
        100, "Mafia"
    )

    assert result.stopped is True
    assert telegram.chunks == [(1,)]
    assert telegram.notices == ["Созыв остановлен"]
    assert notify_port.calls == []


@pytest.mark.asyncio
async def test_empty_group_still_proceeds_to_fresh_dm_candidates():
    state, _, mute, convene, telegram, notify, notify_port = build_components(
        [row(1)],
        muted={1: True},
    )
    original_notice = telegram.send_group_notice

    async def notice_then_unmute(chat_id, text):
        result = await original_notice(chat_id, text)
        mute.muted[1] = False
        return result

    telegram.send_group_notice = notice_then_unmute
    result = await ConveneOrchestrator(convene, telegram, notify).run_convene(
        100, "Mafia"
    )

    assert telegram.notices == [
        "Некого звать: у всех включена пауза или режим «Только в личных сообщениях»"
    ]
    assert [call[0] for call in notify_port.calls] == [1]
    assert result.stopped is False


@pytest.mark.asyncio
async def test_stop_during_dm_refresh_prevents_notify():
    state = FakeState()

    def stop_on_refresh():
        state.stopped = True

    _, participants, _, convene, telegram, notify, notify_port = build_components(
        [row(1)], state=state, on_refresh=stop_on_refresh
    )
    result = await ConveneOrchestrator(convene, telegram, notify).run_convene(
        100, "Mafia"
    )

    assert result.stopped is True
    assert notify_port.calls == []
    assert telegram.notices == ["Созыв остановлен"]
    assert participants.calls == 2


@pytest.mark.asyncio
async def test_finalization_uses_run_id_and_preserves_original_error():
    state, _, _, convene, telegram, notify, _ = build_components([row(1)], state=FakeState())

    async def fail_group(*args, **kwargs):
        raise RuntimeError("group failed")

    telegram.send_group_chunk = fail_group

    with pytest.raises(RuntimeError, match="group failed"):
        await ConveneOrchestrator(convene, telegram, notify).run_convene(100, "Mafia")

    assert state.finalized == [(100, "run-1")]


@pytest.mark.asyncio
async def test_cancellation_is_propagated_and_finalized():
    state, _, _, convene, telegram, notify, _ = build_components([row(1)])

    async def cancel_group(*args, **kwargs):
        raise asyncio.CancelledError

    telegram.send_group_chunk = cancel_group

    with pytest.raises(asyncio.CancelledError):
        await ConveneOrchestrator(convene, telegram, notify).run_convene(100, "Mafia")

    assert state.finalized == [(100, "run-1")]
