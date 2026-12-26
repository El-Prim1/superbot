import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pytest

from infrastructure.scheduler.zovbot import SchedulerConfig, ZovBotScheduler
from services.user.settings import MODE_NAMES


@dataclass
class FakeRepository:
    user_ids: tuple[int, ...] = ()
    chats: dict[int, list[dict]] = field(default_factory=dict)
    cleaned_at: list[int] = field(default_factory=list)

    async def get_dm_user_ids(self):
        return self.user_ids

    async def cleanup_expired_groups(self, *, now):
        self.cleaned_at.append(now)
        return 0

    async def recover_expired_global_mute_unpin_operations(self, *, now):
        return 0

    async def get_pending_global_mute_unpin_operations(self):
        return ()

    async def get_pending_global_mute_pins(self):
        return ()

    async def get_global_mute_pin(self, user_id):
        return None

    async def delete_global_mute_pin(self, user_id):
        return None


class FakeSettings:
    def __init__(self, chats, failures=None):
        self.chats = chats
        self.failures = failures or {}
        self.requested: list[int] = []

    async def get_user_chats(self, user_id):
        self.requested.append(user_id)
        if user_id in self.failures:
            raise self.failures[user_id]
        return self.chats.get(user_id, [])


class FakeTelegram:
    def __init__(self, failures=None):
        self.sent: list[tuple[int, str, dict]] = []
        self.failures = failures or {}

    async def send_message(self, chat_id, text, **kwargs):
        if chat_id in self.failures:
            raise self.failures[chat_id]
        self.sent.append((chat_id, text, kwargs))

    async def unpin_chat_message(self, chat_id, message_id):
        return None


class FakeScheduler:
    def __init__(self):
        self.running = False
        self.jobs = {}
        self.calls = []

    def add_job(self, func, trigger, **kwargs):
        self.calls.append((func, trigger, kwargs))
        self.jobs[kwargs["id"]] = (func, trigger, kwargs)

    def start(self):
        self.running = True

    def shutdown(self, wait=True):
        self.running = False

    def remove_job(self, job_id):
        self.jobs.pop(job_id)


def make_scheduler(*, users=(), chats=None, telegram=None, sleep=None, clock=lambda: 1_700_000_000):
    repository = FakeRepository(tuple(users), chats or {})
    settings = FakeSettings(chats or {})
    scheduler = FakeScheduler()
    delays = []

    async def record_sleep(seconds):
        delays.append(seconds)

    service = ZovBotScheduler(
        repository,
        telegram or FakeTelegram(),
        settings,
        config=SchedulerConfig(
            timezone="UTC",
            weekly_reminder_day="Tuesday",
            weekly_reminder_hour=9,
            weekly_reminder_minute=30,
        ),
        scheduler=scheduler,
        sleep=sleep or record_sleep,
        delay=lambda: 0.5,
        clock=clock,
    )
    return service, repository, settings, scheduler, delays


def test_weekly_job_registration_preserves_cadence_and_is_idempotent():
    service, _, _, scheduler, _ = make_scheduler()

    service.register_zovbot_jobs()
    service.register_zovbot_jobs()

    assert len(scheduler.jobs) == 2
    _, trigger, options = scheduler.jobs[service.WEEKLY_JOB_ID]
    assert trigger == "cron"
    assert options["day_of_week"] == "tue"
    assert options["hour"] == 9
    assert options["minute"] == 30
    assert options["replace_existing"] is True
    _, cleanup_trigger, cleanup_options = scheduler.jobs[
        service.GROUP_CLEANUP_JOB_ID
    ]
    assert cleanup_trigger == "interval"
    assert cleanup_options["hours"] == 1
    assert cleanup_options["replace_existing"] is True


@pytest.mark.asyncio
async def test_scheduler_startup_runs_group_cleanup_for_restart_recovery():
    service, repository, _, scheduler, _ = make_scheduler(
        clock=lambda: 1234
    )

    await service.start()

    assert repository.cleaned_at == [1234]
    assert service.GROUP_CLEANUP_JOB_ID in scheduler.jobs
    await service.stop()


@pytest.mark.asyncio
async def test_weekly_reminder_skips_users_without_chats_and_sends_allowed_users():
    chats = {
        10: [],
        20: [{"chat_id": 200, "title": "Mafia", "mode": "both", "muted_until": 0}],
    }
    telegram = FakeTelegram()
    service, _, settings, _, delays = make_scheduler(
        users=(10, 20), chats=chats, telegram=telegram
    )

    await service._send_weekly_reminders()

    assert settings.requested == [10, 20]
    assert [item[0] for item in telegram.sent] == [20]
    assert len(delays) == 1
    assert telegram.sent[0][2]["disable_web_page_preview"] is True


@pytest.mark.asyncio
async def test_weekly_reminder_contains_escaped_title_mode_and_mute_expiry():
    chats = {
        20: [
            {
                "chat_id": 200,
                "title": "<Mafia>",
                "mode": "dm_only",
                "muted_until": 1_700_000_600,
            }
        ]
    }
    telegram = FakeTelegram()
    service, _, _, _, _ = make_scheduler(
        users=(20,), chats=chats, telegram=telegram
    )

    await service._send_weekly_reminders()

    text = telegram.sent[0][1]
    assert "&lt;Mafia&gt;" in text
    assert MODE_NAMES["dm_only"] in text
    assert "РѕС‚РєР»СЋС‡РµРЅРѕ РґРѕ" in text
    expected_time = datetime.fromtimestamp(1_700_000_600, timezone.utc).strftime("%H:%M")
    assert expected_time in text


@pytest.mark.asyncio
async def test_telegram_error_does_not_stop_following_reminders():
    chats = {
        10: [{"chat_id": 100, "title": "First", "mode": "both", "muted_until": 0}],
        20: [{"chat_id": 200, "title": "Second", "mode": "both", "muted_until": 0}],
    }
    telegram = FakeTelegram(failures={10: RuntimeError("temporary")})
    service, _, _, _, delays = make_scheduler(
        users=(10, 20), chats=chats, telegram=telegram
    )

    await service._send_weekly_reminders()

    assert [item[0] for item in telegram.sent] == [20]
    assert delays == [0.5, 0.5]


@pytest.mark.asyncio
async def test_preparation_error_does_not_stop_following_reminders():
    chats = {
        20: [{"chat_id": 200, "title": "Second", "mode": "both", "muted_until": 0}]
    }
    settings = FakeSettings(chats, failures={10: RuntimeError("database")})
    repository = FakeRepository((10, 20), chats)
    telegram = FakeTelegram()
    service = ZovBotScheduler(
        repository,
        telegram,
        settings,
        sleep=lambda _: asyncio.sleep(0),
        delay=lambda: 0,
    )

    await service._send_weekly_reminders()

    assert [item[0] for item in telegram.sent] == [20]
