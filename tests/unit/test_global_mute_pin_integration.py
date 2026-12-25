from dataclasses import dataclass, field
from uuid import uuid4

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
    operations: dict[str, dict] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)

    async def create_global_mute_unpin_operation_for_user(
        self, user_id, chat_id, message_id, muted_until
    ):
        if self.fail_write:
            raise RuntimeError("database write failed")
        operation_id = str(uuid4())
        operation = {
            "operation_id": operation_id,
            "user_id": user_id,
            "chat_id": chat_id,
            "message_id": message_id,
            "muted_until": muted_until,
            "next_attempt_at": muted_until,
            "status": "pending",
        }
        self.operations[operation_id] = operation
        self.pin = {key: operation[key] for key in ("chat_id", "message_id", "muted_until", "operation_id")}
        return operation_id

    async def get_global_mute_pin(self, user_id):
        return self.pin

    async def delete_global_mute_pin(self, user_id):
        self.pin = None

    async def delete_pending_global_mute_unpin_operation(self, operation_id):
        operation = self.operations.get(operation_id)
        if not operation or operation["status"] != "pending":
            return False
        self.operations.pop(operation_id)
        if self.pin and self.pin["operation_id"] == operation_id:
            self.pin = None
        self.deleted.append(operation_id)
        return True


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
    cancelled: list[str] = field(default_factory=list)

    def schedule_global_mute_unpin(self, operation_id, next_attempt_at):
        if self.fail:
            raise RuntimeError("scheduler unavailable")
        self.scheduled.append((operation_id, next_attempt_at))

    def cancel_global_mute_unpin(self, operation_id):
        self.cancelled.append(operation_id)


def service(*, telegram=None, repo=None, scheduler=None, mute=None):
    return UserSettingsService(
        repository=object(),
        telegram=telegram or Telegram(),
        mute=mute or Mute(),
        pin_repository=repo or PinRepository(),
        scheduler=scheduler or Scheduler(),
    )


@pytest.mark.asyncio
async def test_activation_sends_pins_persists_operation_then_schedules_it():
    telegram, repo, scheduler, mute = Telegram(), PinRepository(), Scheduler(), Mute()
    settings = service(telegram=telegram, repo=repo, scheduler=scheduler, mute=mute)

    until = await settings.set_global_mute(42)

    operation_id = repo.pin["operation_id"]
    assert telegram.sent[0][0] == 42
    assert telegram.pinned == [(42, 501, True)]
    assert repo.operations[operation_id]["next_attempt_at"] == until
    assert scheduler.scheduled == [(operation_id, until)]


@pytest.mark.asyncio
async def test_send_or_pin_failure_does_not_persist_or_schedule():
    for telegram in (Telegram(send_error=RuntimeError("send")), Telegram(pin_error=RuntimeError("pin"))):
        repo, scheduler = PinRepository(), Scheduler()
        with pytest.raises(RuntimeError):
            await service(telegram=telegram, repo=repo, scheduler=scheduler).set_global_mute(42)
        assert repo.pin is None
        assert repo.operations == {}
        assert scheduler.scheduled == []


@pytest.mark.asyncio
async def test_database_failure_compensates_unpin_and_preserves_prior_operation():
    repo, scheduler = PinRepository(fail_write=True), Scheduler()
    old_service = service(repo=repo, scheduler=scheduler)
    old_service.pin_repository.fail_write = False
    await old_service.set_global_mute(42)
    old_pin = repo.pin
    old_operations = dict(repo.operations)
    repo.fail_write = True
    telegram = Telegram()

    with pytest.raises(RuntimeError):
        await service(telegram=telegram, repo=repo, scheduler=scheduler).set_global_mute(42)

    assert telegram.unpinned == [(42, 501)]
    assert repo.pin == old_pin
    assert repo.operations == old_operations


@pytest.mark.asyncio
async def test_scheduler_failure_keeps_operation_and_current_pointer_for_restore():
    repo, scheduler = PinRepository(), Scheduler(fail=True)
    with pytest.raises(RuntimeError):
        await service(repo=repo, scheduler=scheduler).set_global_mute(42)
    assert repo.pin is not None
    assert repo.pin["operation_id"] in repo.operations


@pytest.mark.asyncio
async def test_extension_keeps_old_operation_and_schedules_new_operation():
    telegram, repo, scheduler, mute = Telegram(), PinRepository(), Scheduler(), Mute()
    settings = service(telegram=telegram, repo=repo, scheduler=scheduler, mute=mute)

    await settings.set_global_mute(42)
    old_operation_id = repo.pin["operation_id"]
    await settings.set_global_mute(42)
    new_operation_id = repo.pin["operation_id"]

    assert old_operation_id != new_operation_id
    assert set(repo.operations) == {old_operation_id, new_operation_id}
    assert [item[0] for item in scheduler.scheduled] == [old_operation_id, new_operation_id]
    assert repo.pin["message_id"] == 502
    assert telegram.unpinned == [(42, 501)]


@pytest.mark.asyncio
async def test_clear_unpins_then_removes_and_cancels_only_current_operation():
    repo, scheduler, telegram = PinRepository(), Scheduler(), Telegram()
    settings = service(telegram=telegram, repo=repo, scheduler=scheduler)
    await settings.set_global_mute(42)
    operation_id = repo.pin["operation_id"]

    await settings.clear_global_mute(42)

    assert telegram.unpinned == [(42, 501)]
    assert scheduler.cancelled == [operation_id]
    assert repo.pin is None
    assert operation_id not in repo.operations


@pytest.mark.asyncio
async def test_clear_preserves_operation_and_schedule_on_temporary_unpin_failure():
    repo, scheduler, telegram = PinRepository(), Scheduler(), Telegram()
    settings = service(telegram=telegram, repo=repo, scheduler=scheduler)
    await settings.set_global_mute(42)
    operation_id = repo.pin["operation_id"]
    telegram.unpin_error = RuntimeError("network")

    await settings.clear_global_mute(42)

    assert operation_id in repo.operations
    assert scheduler.cancelled == []


@pytest.mark.asyncio
async def test_clear_deletes_operation_when_message_is_already_absent():
    repo, scheduler = PinRepository(), Scheduler()
    settings = service(
        telegram=Telegram(unpin_error=TelegramBadRequest(object(), "not pinned")),
        repo=repo,
        scheduler=scheduler,
    )
    await settings.set_global_mute(42)
    operation_id = repo.pin["operation_id"]

    await settings.clear_global_mute(42)

    assert repo.pin is None
    assert repo.operations == {}
    assert scheduler.cancelled == [operation_id]
