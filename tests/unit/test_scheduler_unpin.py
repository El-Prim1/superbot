import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pytest
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramServerError,
)

from infrastructure.scheduler.zovbot import SchedulerConfig, ZovBotScheduler


@dataclass
class OperationRepository:
    operations: dict[str, dict] = field(default_factory=dict)
    reject_claims: set[str] = field(default_factory=set)
    fail_reads: bool = False
    events: list[str] = field(default_factory=list)
    group_cleanup_times: list[int] = field(default_factory=list)

    async def get_dm_user_ids(self):
        return ()

    async def cleanup_expired_groups(self, *, now):
        self.group_cleanup_times.append(now)
        return 0

    async def get_global_mute_unpin_operation(self, operation_id):
        self.events.append("read")
        if self.fail_reads:
            raise RuntimeError("postgres unavailable")
        return self.operations.get(operation_id)

    async def get_pending_global_mute_unpin_operations(self):
        self.events.append("pending")
        return tuple(op.copy() for op in self.operations.values() if op["status"] == "pending")

    async def claim_global_mute_unpin_operation(self, operation_id, *, now):
        self.events.append("claim")
        op = self.operations.get(operation_id)
        if operation_id in self.reject_claims or not op or op["status"] != "pending" or op["next_attempt_at"] > now:
            return None
        op["status"] = "processing"
        op["processing_at"] = now
        op["attempt_count"] += 1
        return op.copy()

    async def recover_expired_global_mute_unpin_operations(self, *, now):
        self.events.append("recover")
        recovered = 0
        for op in self.operations.values():
            if op["status"] == "processing" and op["processing_at"] <= now - 300:
                op["status"] = "pending"
                op["processing_at"] = None
                op["next_attempt_at"] = min(op["next_attempt_at"], now)
                recovered += 1
        return recovered

    async def return_global_mute_unpin_operation_to_pending(
        self, operation_id, processing_at, next_attempt_at, error, *, now, max_attempts=5
    ):
        self.events.append("retry-state")
        op = self.operations[operation_id]
        if op["status"] != "processing" or op["processing_at"] != processing_at:
            return False
        op["processing_at"] = None
        op["last_error"] = error
        if op["attempt_count"] >= max_attempts:
            op["status"] = "failed"
            op["failed_at"] = now
        else:
            op["status"] = "pending"
            op["next_attempt_at"] = next_attempt_at
        return True

    async def fail_global_mute_unpin_operation(self, operation_id, processing_at, error, *, now):
        self.events.append("permanent-state")
        op = self.operations[operation_id]
        if op["status"] != "processing" or op["processing_at"] != processing_at:
            return False
        op.update(status="failed", processing_at=None, failed_at=now, last_error=error)
        return True

    async def complete_global_mute_unpin_operation(self, operation_id, processing_at):
        self.events.append("complete")
        op = self.operations.get(operation_id)
        if not op or op["status"] != "processing" or op["processing_at"] != processing_at:
            return False
        op["status"] = "completed"
        return True

    def add(self, operation_id, *, user_id=1, chat_id=10, message_id=100, due=1000):
        self.operations[operation_id] = {
            "operation_id": operation_id,
            "user_id": user_id,
            "chat_id": chat_id,
            "message_id": message_id,
            "muted_until": due,
            "next_attempt_at": due,
            "created_at": due - 10,
            "status": "pending",
            "processing_at": None,
            "attempt_count": 0,
            "last_error": None,
            "failed_at": None,
        }


class Telegram:
    def __init__(self, errors=()):
        self.errors = list(errors)
        self.unpinned = []
        self.repository = None

    async def send_message(self, chat_id, text, **kwargs):
        return None

    async def unpin_chat_message(self, chat_id, message_id):
        if self.repository:
            self.repository.events.append("telegram")
        if self.errors:
            error = self.errors.pop(0)
            if error:
                raise error
        self.unpinned.append((chat_id, message_id))


class Scheduler:
    def __init__(self):
        self.running = True
        self.jobs = {}
        self.added_jobs = []
        self.shutdown_calls = []

    def add_job(self, func, trigger, **kwargs):
        self.added_jobs.append(kwargs["id"])
        self.jobs[kwargs["id"]] = (func, trigger, kwargs)

    def remove_job(self, job_id):
        self.jobs.pop(job_id)

    def start(self):
        self.running = True

    def shutdown(self, wait=True):
        self.shutdown_calls.append(wait)
        self.running = False


def make_service(repository, telegram=None, *, now=1000, scheduler=None):
    telegram = telegram or Telegram()
    telegram.repository = repository
    return ZovBotScheduler(
        repository,
        telegram,
        object(),
        config=SchedulerConfig(timezone="UTC"),
        scheduler=scheduler or Scheduler(),
        clock=lambda: now,
    ), telegram


def operation_id(number):
    return f"op-{number}"


def test_operations_have_independent_stable_idempotent_jobs_and_cancel():
    repository = OperationRepository()
    service, _ = make_service(repository)
    service.schedule_global_mute_unpin("a", 1200)
    service.schedule_global_mute_unpin("b", 1300)
    service.schedule_global_mute_unpin("a", 1400)

    assert set(service.scheduler.jobs) == {
        "zovbot:global_mute_unpin:a",
        "zovbot:global_mute_unpin:b",
    }
    assert service.scheduler.jobs["zovbot:global_mute_unpin:a"][2]["run_date"] == datetime.fromtimestamp(1400, timezone.utc)
    service.cancel_global_mute_unpin("a")
    assert set(service.scheduler.jobs) == {"zovbot:global_mute_unpin:b"}


@pytest.mark.asyncio
async def test_successful_unpin_completes_operation_and_api_is_outside_repository_transaction():
    repo = OperationRepository()
    repo.add("a")
    service, telegram = make_service(repo)
    await service._unpin_global_mute("a")
    assert telegram.unpinned == [(10, 100)]
    assert repo.operations["a"]["status"] == "completed"
    assert repo.events.index("telegram") < repo.events.index("complete")


@pytest.mark.asyncio
async def test_missing_message_completes_operation_idempotently():
    repo = OperationRepository()
    repo.add("a")
    service, _ = make_service(repo, Telegram([TelegramNotFound(object(), "missing")]))
    await service._unpin_global_mute("a")
    assert repo.operations["a"]["status"] == "completed"


@pytest.mark.asyncio
async def test_confirmed_bad_request_absence_completes_but_other_bad_request_fails():
    repo = OperationRepository()
    repo.add("absent")
    repo.add("bad", message_id=101)
    service, _ = make_service(
        repo,
        Telegram([
            TelegramBadRequest(object(), "message is not pinned"),
            TelegramBadRequest(object(), "not enough rights"),
        ]),
    )
    await service._unpin_global_mute("absent")
    await service._unpin_global_mute("bad")
    assert repo.operations["absent"]["status"] == "completed"
    assert repo.operations["bad"]["status"] == "failed"


@pytest.mark.asyncio
async def test_temporary_error_schedules_backoff_retry():
    repo = OperationRepository()
    repo.add("a")
    scheduler = Scheduler()
    service, _ = make_service(repo, Telegram([TelegramNetworkError(object(), "network")]), scheduler=scheduler)
    await service._unpin_global_mute("a")
    assert repo.operations["a"]["status"] == "pending"
    assert repo.operations["a"]["next_attempt_at"] == 1005
    assert "zovbot:global_mute_unpin:a" in scheduler.jobs


@pytest.mark.asyncio
async def test_retry_after_is_used_exactly():
    repo = OperationRepository()
    repo.add("a")
    service, _ = make_service(repo, Telegram([TelegramRetryAfter(object(), "flood", 37)]))
    await service._unpin_global_mute("a")
    assert repo.operations["a"]["next_attempt_at"] == 1037


@pytest.mark.asyncio
async def test_permanent_server_classified_api_error_marks_failed_without_retry():
    repo = OperationRepository()
    repo.add("a")
    service, _ = make_service(repo, Telegram([TelegramAPIError(object(), "permanent")]))
    await service._unpin_global_mute("a")
    assert repo.operations["a"]["status"] == "failed"
    assert repo.operations["a"]["failed_at"] == 1000


@pytest.mark.asyncio
async def test_fifth_temporary_failure_transitions_to_failed():
    repo = OperationRepository()
    repo.add("a")
    telegram = Telegram([TelegramNetworkError(object(), "network") for _ in range(5)])
    service, _ = make_service(repo, telegram)
    for attempt in range(5):
        await service._unpin_global_mute("a")
        if attempt < 4:
            repo.operations["a"]["next_attempt_at"] = 1000
    assert repo.operations["a"]["attempt_count"] == 5
    assert repo.operations["a"]["status"] == "failed"
    assert service.scheduler.added_jobs == ["zovbot:global_mute_unpin:a"] * 4


@pytest.mark.asyncio
async def test_rejected_concurrent_claim_does_not_call_telegram_or_change_operation():
    repo = OperationRepository()
    repo.add("a")
    repo.reject_claims.add("a")
    service, telegram = make_service(repo)
    await service._unpin_global_mute("a")
    assert telegram.unpinned == []
    assert repo.operations["a"]["attempt_count"] == 0


@pytest.mark.asyncio
async def test_lost_lease_prevents_completion_and_retry_update():
    repo = OperationRepository()
    repo.add("a")
    telegram = Telegram([TelegramNetworkError(object(), "network")])
    service, _ = make_service(repo, telegram)
    original_return = repo.return_global_mute_unpin_operation_to_pending

    async def lease_taken(operation_id, processing_at, next_attempt_at, error, *, now, max_attempts=5):
        repo.operations[operation_id]["processing_at"] = processing_at + 300
        return await original_return(operation_id, processing_at, next_attempt_at, error, now=now, max_attempts=max_attempts)

    repo.return_global_mute_unpin_operation_to_pending = lease_taken
    await service._unpin_global_mute("a")
    assert repo.operations["a"]["status"] == "processing"
    assert not service.scheduler.jobs


@pytest.mark.asyncio
async def test_startup_recovers_expired_processing_and_restores_pending_only():
    repo = OperationRepository()
    repo.add("pending", due=1200)
    repo.add("processing", due=500)
    repo.operations["processing"].update(status="processing", processing_at=500)
    repo.add("failed", due=500)
    repo.operations["failed"].update(status="failed", failed_at=900)
    service, _ = make_service(repo)
    await service._restore_global_mute_pins()
    assert set(service.scheduler.jobs) == {
        "zovbot:global_mute_unpin:pending",
        "zovbot:global_mute_unpin:processing",
    }
    await service._restore_global_mute_pins()
    assert len(service.scheduler.jobs) == 2


@pytest.mark.asyncio
async def test_startup_restores_unpin_jobs_and_runs_group_retention_cleanup():
    repo = OperationRepository()
    repo.add("pending", due=900)
    service, _ = make_service(repo, now=1000)
    service.scheduler.running = False

    await service.start()

    assert repo.group_cleanup_times == [1000]
    assert "zovbot:global_mute_unpin:pending" in service.scheduler.jobs
    assert service.GROUP_CLEANUP_JOB_ID in service.scheduler.jobs
    await service.stop()


@pytest.mark.asyncio
async def test_multiple_operations_same_user_are_independent_and_old_completion_keeps_new():
    repo = OperationRepository()
    repo.add("old", user_id=7, message_id=70)
    repo.add("new", user_id=7, message_id=71)
    service, telegram = make_service(repo)
    service.schedule_global_mute_unpin("old", 1000)
    service.schedule_global_mute_unpin("new", 1000)
    await service._unpin_global_mute("old")
    assert telegram.unpinned == [(10, 70)]
    assert repo.operations["old"]["status"] == "completed"
    assert repo.operations["new"]["status"] == "pending"
    assert "zovbot:global_mute_unpin:new" in service.scheduler.jobs


@pytest.mark.asyncio
async def test_one_operation_error_does_not_block_another():
    repo = OperationRepository()
    repo.add("bad", message_id=80)
    repo.add("good", message_id=81)
    service, _ = make_service(repo, Telegram([TelegramNetworkError(object(), "network"), None]))
    await asyncio.gather(service._unpin_global_mute("bad"), service._unpin_global_mute("good"))
    assert repo.operations["bad"]["status"] == "pending"
    assert repo.operations["good"]["status"] == "completed"
