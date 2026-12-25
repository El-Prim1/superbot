import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramNotFound

from infrastructure.scheduler.zovbot import SchedulerConfig, ZovBotScheduler


@dataclass
class PinRepository:
    pins: dict[int, dict] = field(default_factory=dict)
    global_mutes: dict[int, int] = field(default_factory=dict)
    pending_error: Exception | None = None
    deleted: list[int] = field(default_factory=list)

    async def get_dm_user_ids(self):
        return ()

    async def get_pending_global_mute_pins(self):
        if self.pending_error:
            raise self.pending_error
        return tuple(self.pins.values())

    async def get_global_mute_pin(self, user_id):
        return self.pins.get(user_id)

    async def get_global_mute(self, user_id):
        return self.global_mutes.get(user_id, 0)

    async def delete_global_mute_pin(self, user_id):
        self.deleted.append(user_id)
        self.pins.pop(user_id, None)


class Telegram:
    def __init__(self, error=None):
        self.error = error
        self.unpinned: list[tuple[int, int]] = []

    async def send_message(self, chat_id, text, **kwargs):
        return None

    async def unpin_chat_message(self, chat_id, message_id):
        if self.error:
            raise self.error
        self.unpinned.append((chat_id, message_id))


class Scheduler:
    def __init__(self):
        self.running = True
        self.jobs = {}
        self.shutdown_calls: list[bool] = []

    def add_job(self, func, trigger, **kwargs):
        self.jobs[kwargs["id"]] = (func, trigger, kwargs)

    def remove_job(self, job_id):
        self.jobs.pop(job_id)

    def start(self):
        self.running = True

    def shutdown(self, wait=True):
        self.shutdown_calls.append(wait)
        self.running = False


def make_service(repository, telegram, scheduler=None, *, now=2_000):
    return ZovBotScheduler(
        repository,
        telegram,
        object(),
        config=SchedulerConfig(timezone="UTC"),
        scheduler=scheduler or Scheduler(),
        clock=lambda: now,
    )


def pin(*, user_id=1, chat_id=10, message_id=100, muted_until=2_000):
    return {
        "user_id": user_id,
        "chat_id": chat_id,
        "message_id": message_id,
        "muted_until": muted_until,
    }


def test_schedule_uses_stable_id_and_expected_execution_time():
    repository = PinRepository()
    telegram = Telegram()
    scheduler = Scheduler()
    service = make_service(repository, telegram, scheduler)

    service.schedule_global_mute_unpin(1, 10, 100, 2_100)
    service.schedule_global_mute_unpin(1, 10, 100, 2_200)

    assert list(scheduler.jobs) == ["zovbot:global_mute_unpin:1"]
    _, trigger, options = scheduler.jobs["zovbot:global_mute_unpin:1"]
    assert trigger == "date"
    assert options["replace_existing"] is True
    assert options["args"] == [1, 10, 100, 2_200]
    assert options["run_date"] == datetime.fromtimestamp(2_200, timezone.utc)


def test_cancel_removes_obsolete_job_without_touching_database():
    repository = PinRepository(pins={1: pin()})
    scheduler = Scheduler()
    service = make_service(repository, Telegram(), scheduler)
    service.schedule_global_mute_unpin(1, 10, 100, 2_000)

    service.cancel_global_mute_unpin(1)

    assert scheduler.jobs == {}
    assert repository.pins[1]["message_id"] == 100


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changed_pin",
    [
        {"chat_id": 11, "message_id": 100, "muted_until": 2_000},
        {"chat_id": 10, "message_id": 101, "muted_until": 2_000},
        {"chat_id": 10, "message_id": 100, "muted_until": 2_100},
    ],
)
async def test_stale_job_never_unpins_current_replacement(changed_pin):
    repository = PinRepository(
        pins={1: {"user_id": 1, **changed_pin}},
        global_mutes={1: changed_pin["muted_until"]},
    )
    telegram = Telegram()
    service = make_service(repository, telegram)

    await service._unpin_global_mute(1, 10, 100, 2_000)

    assert telegram.unpinned == []
    assert repository.deleted == []
    assert repository.pins[1]["message_id"] == changed_pin["message_id"]


@pytest.mark.asyncio
async def test_mute_extension_blocks_old_job_even_when_pin_identity_matches():
    repository = PinRepository(
        pins={1: pin(muted_until=2_000)},
        global_mutes={1: 2_100},
    )
    telegram = Telegram()
    service = make_service(repository, telegram)

    await service._unpin_global_mute(1, 10, 100, 2_000)

    assert telegram.unpinned == []
    assert repository.deleted == []


@pytest.mark.asyncio
async def test_current_expired_pin_is_unpinned_and_deleted():
    repository = PinRepository(
        pins={1: pin(muted_until=2_000)},
        global_mutes={1: 2_000},
    )
    telegram = Telegram()
    service = make_service(repository, telegram)

    await service._unpin_global_mute(1, 10, 100, 2_000)

    assert telegram.unpinned == [(10, 100)]
    assert repository.deleted == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [TelegramBadRequest(object(), "not found"), TelegramNotFound(object(), "gone")])
async def test_already_absent_message_is_terminal_and_cleans_pin(error):
    repository = PinRepository(
        pins={1: pin(muted_until=2_000)},
        global_mutes={1: 2_000},
    )
    service = make_service(repository, Telegram(error))

    await service._unpin_global_mute(1, 10, 100, 2_000)

    assert repository.deleted == [1]


@pytest.mark.asyncio
async def test_transient_telegram_error_preserves_pending_pin():
    repository = PinRepository(
        pins={1: pin(muted_until=2_000)},
        global_mutes={1: 2_000},
    )
    service = make_service(
        repository,
        Telegram(TelegramNetworkError(object(), "network")),
    )

    await service._unpin_global_mute(1, 10, 100, 2_000)

    assert repository.deleted == []
    assert repository.pins[1]["message_id"] == 100


@pytest.mark.asyncio
async def test_restore_schedules_future_jobs_and_is_idempotent():
    repository = PinRepository(
        pins={
            1: pin(muted_until=2_100),
            2: pin(user_id=2, chat_id=20, message_id=200, muted_until=2_200),
        },
        global_mutes={1: 2_100, 2: 2_200},
    )
    scheduler = Scheduler()
    service = make_service(repository, Telegram(), scheduler)

    await service._restore_global_mute_pins()
    await service._restore_global_mute_pins()

    assert set(scheduler.jobs) == {
        "zovbot:global_mute_unpin:1",
        "zovbot:global_mute_unpin:2",
    }
    assert len(scheduler.jobs) == 2
    assert repository.deleted == []


@pytest.mark.asyncio
async def test_start_restores_pending_jobs_once_and_stop_closes_scheduler():
    repository = PinRepository(
        pins={1: pin(muted_until=2_100)},
        global_mutes={1: 2_100},
    )
    scheduler = Scheduler()
    scheduler.running = False
    service = make_service(repository, Telegram(), scheduler)

    await service.start()
    await service.start()

    assert scheduler.running is True
    assert set(scheduler.jobs) == {
        service.WEEKLY_JOB_ID,
        "zovbot:global_mute_unpin:1",
    }

    await service.stop()

    assert scheduler.running is False
    assert scheduler.shutdown_calls == [True]


@pytest.mark.asyncio
async def test_restore_executes_expired_job_and_does_not_call_telegram_for_obsolete_row():
    repository = PinRepository(
        pins={
            1: pin(muted_until=1_900),
            2: pin(user_id=2, chat_id=20, message_id=201, muted_until=1_900),
        },
        global_mutes={1: 1_900, 2: 2_100},
    )
    telegram = Telegram()
    service = make_service(repository, telegram, now=2_000)

    await service._restore_global_mute_pins()

    assert telegram.unpinned == [(10, 100)]
    assert repository.deleted == [1]


@pytest.mark.asyncio
async def test_postgres_error_does_not_become_successful_unpin():
    repository = PinRepository(
        pins={1: pin(muted_until=2_000)},
        global_mutes={1: 2_000},
    )
    repository.pending_error = RuntimeError("database unavailable")
    service = make_service(repository, Telegram())

    with pytest.raises(RuntimeError):
        await service._restore_global_mute_pins()


@pytest.mark.asyncio
async def test_cancellation_is_propagated_and_pin_is_preserved():
    repository = PinRepository(
        pins={1: pin(muted_until=2_000)},
        global_mutes={1: 2_000},
    )
    service = make_service(repository, Telegram(asyncio.CancelledError()))

    with pytest.raises(asyncio.CancelledError):
        await service._unpin_global_mute(1, 10, 100, 2_000)

    assert repository.deleted == []
