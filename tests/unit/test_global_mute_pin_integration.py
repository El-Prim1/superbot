from dataclasses import dataclass, field

import pytest
from aiogram.exceptions import TelegramBadRequest

from services.user.settings import UserSettingsService


@dataclass
class Mute:
    until: int = 0

    async def set_global_mute(self, user_id):
        self.until += 3600
        return self.until

    async def clear_global_mute(self, user_id):
        self.until = 0


@dataclass
class PinRepository:
    pin: dict | None = None
    fail_write: bool = False
    deleted: int = 0

    async def set_global_mute_pin(self, user_id, chat_id, message_id, muted_until):
        if self.fail_write:
            raise RuntimeError("database write failed")
        self.pin = {"chat_id": chat_id, "message_id": message_id, "muted_until": muted_until}

    async def get_global_mute_pin(self, user_id):
        return self.pin

    async def delete_global_mute_pin(self, user_id):
        self.deleted += 1
        self.pin = None


class Telegram:
    def __init__(self, *, send_error=None, pin_error=None, unpin_error=None):
        self.send_error = send_error
        self.pin_error = pin_error
        self.unpin_error = unpin_error
        self.sent = []
        self.pinned = []
        self.unpinned = []

    async def get_chat_title(self, chat_id):
        return "Group"

    async def get_member_status(self, chat_id, user_id):
        return "member"

    async def send_message(self, chat_id, text):
        if self.send_error:
            raise self.send_error
        self.sent.append((chat_id, text))
        return type("Sent", (), {"message_id": 500 + len(self.sent)})()

    async def pin_chat_message(self, chat_id, message_id, *, disable_notification):
        if self.pin_error:
            raise self.pin_error
        self.pinned.append((chat_id, message_id, disable_notification))

    async def unpin_chat_message(self, chat_id, message_id):
        if self.unpin_error:
            raise self.unpin_error
        self.unpinned.append((chat_id, message_id))


@dataclass
class Scheduler:
    fail: bool = False
    scheduled: list[tuple] = field(default_factory=list)
    cancelled: list[int] = field(default_factory=list)

    def schedule_global_mute_unpin(self, *args):
        if self.fail:
            raise RuntimeError("scheduler unavailable")
        self.scheduled.append(args)

    def cancel_global_mute_unpin(self, user_id):
        self.cancelled.append(user_id)


def service(*, telegram=None, repo=None, scheduler=None, mute=None):
    return UserSettingsService(
        repository=object(),
        telegram=telegram or Telegram(),
        mute=mute or Mute(),
        pin_repository=repo or PinRepository(),
        scheduler=scheduler or Scheduler(),
    )


@pytest.mark.asyncio
async def test_activation_sends_pins_persists_then_schedules_correct_expiry():
    telegram, repo, scheduler, mute = Telegram(), PinRepository(), Scheduler(), Mute()
    settings = service(telegram=telegram, repo=repo, scheduler=scheduler, mute=mute)

    until = await settings.set_global_mute(42)

    assert telegram.sent[0][0] == 42
    assert telegram.pinned == [(42, 501, True)]
    assert repo.pin == {"chat_id": 42, "message_id": 501, "muted_until": until}
    assert scheduler.scheduled == [(42, 42, 501, until)]


@pytest.mark.asyncio
async def test_send_or_pin_failure_does_not_persist_or_schedule():
    for telegram in (Telegram(send_error=RuntimeError("send")), Telegram(pin_error=RuntimeError("pin"))):
        repo, scheduler = PinRepository(), Scheduler()
        with pytest.raises(RuntimeError):
            await service(telegram=telegram, repo=repo, scheduler=scheduler).set_global_mute(42)
        assert repo.pin is None
        assert scheduler.scheduled == []


@pytest.mark.asyncio
async def test_database_failure_compensates_unpin_and_preserves_prior_record():
    old_pin = {"chat_id": 42, "message_id": 400, "muted_until": 9000}
    repo = PinRepository(pin=old_pin, fail_write=True)
    telegram, scheduler = Telegram(), Scheduler()

    with pytest.raises(RuntimeError):
        await service(telegram=telegram, repo=repo, scheduler=scheduler).set_global_mute(42)

    assert telegram.unpinned == [(42, 501)]
    assert repo.pin == old_pin
    assert scheduler.scheduled == []


@pytest.mark.asyncio
async def test_failed_compensation_keeps_prior_record_for_recovery():
    old_pin = {"chat_id": 42, "message_id": 400, "muted_until": 9000}
    repo = PinRepository(pin=old_pin, fail_write=True)
    telegram = Telegram(unpin_error=RuntimeError("unpin"))

    with pytest.raises(RuntimeError):
        await service(telegram=telegram, repo=repo).set_global_mute(42)

    assert repo.pin == old_pin


@pytest.mark.asyncio
async def test_scheduler_failure_keeps_persisted_pin_for_restart_recovery():
    repo, scheduler = PinRepository(), Scheduler(fail=True)
    with pytest.raises(RuntimeError):
        await service(repo=repo, scheduler=scheduler).set_global_mute(42)
    assert repo.pin is not None


@pytest.mark.asyncio
async def test_extension_replaces_record_and_schedule_without_duplicate():
    telegram, repo, scheduler, mute = Telegram(), PinRepository(), Scheduler(), Mute()
    settings = service(telegram=telegram, repo=repo, scheduler=scheduler, mute=mute)

    await settings.set_global_mute(42)
    await settings.set_global_mute(42)

    assert len(scheduler.scheduled) == 2
    assert repo.pin["message_id"] == 502
    assert repo.pin["muted_until"] == scheduler.scheduled[-1][3]
    assert telegram.unpinned == [(42, 501)]


@pytest.mark.asyncio
async def test_clear_cancels_unpins_and_deletes_record():
    repo = PinRepository(pin={"chat_id": 42, "message_id": 501, "muted_until": 9000})
    telegram, scheduler = Telegram(), Scheduler()

    await service(telegram=telegram, repo=repo, scheduler=scheduler).clear_global_mute(42)

    assert scheduler.cancelled == [42]
    assert telegram.unpinned == [(42, 501)]
    assert repo.pin is None
    assert repo.deleted == 1


@pytest.mark.asyncio
async def test_clear_preserves_pin_record_on_temporary_unpin_failure():
    repo = PinRepository(pin={"chat_id": 42, "message_id": 501, "muted_until": 9000})
    telegram = Telegram(unpin_error=RuntimeError("network"))

    await service(telegram=telegram, repo=repo).clear_global_mute(42)

    assert repo.pin is not None
    assert repo.deleted == 0


@pytest.mark.asyncio
async def test_clear_deletes_record_when_message_is_already_absent():
    repo = PinRepository(pin={"chat_id": 42, "message_id": 501, "muted_until": 9000})
    telegram = Telegram(unpin_error=TelegramBadRequest(object(), "not pinned"))

    await service(telegram=telegram, repo=repo).clear_global_mute(42)

    assert repo.pin is None
    assert repo.deleted == 1
