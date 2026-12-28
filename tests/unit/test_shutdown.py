import asyncio
import socket

import aiohttp
import pytest

import main as main_module


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.asyncio
async def test_application_wires_routers_and_shuts_down_in_dependency_order(monkeypatch):
    port = _free_port()
    monkeypatch.setattr(main_module, "PORT", port)
    monkeypatch.setattr(main_module, "DATABASE_URL", "postgresql://test")
    lifecycle = []
    stop_polling = asyncio.Event()
    created_dispatchers = []

    class FakePool:
        async def close(self):
            lifecycle.append("pool-stop")

    class FakeSession:
        async def close(self):
            lifecycle.append("bot-stop")

    class FakeBot:
        def __init__(self, token):
            self.session = FakeSession()
            lifecycle.append("bot-start")

        async def delete_webhook(self):
            lifecycle.append("webhook-deleted")

    class FakeScheduler:
        def __init__(self, repository, telegram, settings):
            self.repository = repository

        async def start(self):
            lifecycle.append("scheduler-start")

        async def stop(self):
            lifecycle.append("scheduler-stop")

    async def fake_create_pool(dsn):
        lifecycle.append("pool-start")
        return FakePool()

    async def fake_migrations(pool):
        lifecycle.append("migrations")

    async def fake_start_polling(self, bot, **kwargs):
        created_dispatchers.append(self)
        lifecycle.append("polling-start")
        await stop_polling.wait()

    monkeypatch.setattr(main_module, "Bot", FakeBot)
    monkeypatch.setattr(main_module, "create_pool", fake_create_pool)
    monkeypatch.setattr(main_module, "run_migrations", fake_migrations)
    monkeypatch.setattr(main_module, "close_pool", lambda pool: pool.close())
    monkeypatch.setattr(main_module, "ZovBotScheduler", FakeScheduler)
    monkeypatch.setattr(main_module.Dispatcher, "start_polling", fake_start_polling)

    main_task = asyncio.create_task(main_module.main())

    async def wait_for_health():
        async with aiohttp.ClientSession() as http:
            while True:
                try:
                    async with http.get(
                        f"http://127.0.0.1:{port}/health",
                        timeout=aiohttp.ClientTimeout(total=1),
                    ) as response:
                        if response.status == 200:
                            return
                except (aiohttp.ClientError, TimeoutError):
                    await asyncio.sleep(0.05)

    await asyncio.wait_for(wait_for_health(), timeout=5)
    assert lifecycle.index("scheduler-start") < lifecycle.index("polling-start")
    stop_polling.set()
    await asyncio.wait_for(main_task, timeout=5)

    assert len(created_dispatchers) == 1
    assert [router.name for router in created_dispatchers[0].sub_routers] == ["system"]
    system_router = created_dispatchers[0].sub_routers[0]
    assert [router.name for router in system_router.sub_routers] == [
        "group",
        "zovbot-private-gate",
        "mafia-gate",
    ]
    assert lifecycle.index("scheduler-stop") < lifecycle.index("bot-stop")
    assert lifecycle.index("bot-stop") < lifecycle.index("pool-stop")

    async with aiohttp.ClientSession() as http:
        with pytest.raises((aiohttp.ClientConnectorError, OSError)):
            await http.get(f"http://127.0.0.1:{port}/health")


@pytest.mark.asyncio
async def test_scheduler_start_failure_closes_bot_and_pool(monkeypatch):
    events = []

    class FakePool:
        async def close(self):
            events.append("pool-stop")

    class FakeSession:
        async def close(self):
            events.append("bot-stop")

    class FakeBot:
        def __init__(self, token):
            self.session = FakeSession()

    class FailedScheduler:
        def __init__(self, repository, telegram, settings):
            pass

        async def start(self):
            events.append("scheduler-start")
            raise RuntimeError("scheduler startup failed")

        async def stop(self):
            events.append("scheduler-stop")

    async def create_pool(dsn):
        return FakePool()

    async def migrations(pool):
        return None

    monkeypatch.setattr(main_module, "DATABASE_URL", "postgresql://test")
    monkeypatch.setattr(main_module, "Bot", FakeBot)
    monkeypatch.setattr(main_module, "create_pool", create_pool)
    monkeypatch.setattr(main_module, "run_migrations", migrations)
    monkeypatch.setattr(main_module, "close_pool", lambda pool: pool.close())
    monkeypatch.setattr(main_module, "ZovBotScheduler", FailedScheduler)

    with pytest.raises(RuntimeError, match="scheduler startup failed"):
        await main_module.main()

    assert events == ["scheduler-start", "scheduler-stop", "bot-stop", "pool-stop"]
