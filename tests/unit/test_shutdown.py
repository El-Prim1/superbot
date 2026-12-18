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
async def test_graceful_shutdown(monkeypatch):
    port = _free_port()
    monkeypatch.setattr(main_module, "PORT", port)

    stop_polling = asyncio.Event()

    async def fake_delete_webhook(self, *args, **kwargs):
        return True

    async def fake_start_polling(self, *args, **kwargs):
        await stop_polling.wait()

    monkeypatch.setattr(main_module.Bot, "delete_webhook", fake_delete_webhook)
    monkeypatch.setattr(main_module.Dispatcher, "start_polling", fake_start_polling)

    main_task = asyncio.create_task(main_module.main())

    # Подождать запуска HTTP-сервера и убедиться, что /health отвечает.
    async def wait_for_health():
        async with aiohttp.ClientSession() as http:
            while True:
                try:
                    async with http.get(
                        f"http://127.0.0.1:{port}/health",
                        timeout=aiohttp.ClientTimeout(total=1),
                    ) as resp:
                        if resp.status == 200:
                            return
                except Exception:
                    pass
                await asyncio.sleep(0.05)

    await asyncio.wait_for(wait_for_health(), timeout=5)

    async with aiohttp.ClientSession() as http:
        async with http.get(f"http://127.0.0.1:{port}/health") as resp:
            assert resp.status == 200
            assert await resp.text() == "OK"

    # Сигнал завершения: polling останавливается, сервер и сессия освобождаются.
    stop_polling.set()
    await asyncio.wait_for(main_task, timeout=5)

    # HTTP-сервер остановлен: соединение к порту отклоняется.
    async with aiohttp.ClientSession() as http:
        with pytest.raises((aiohttp.ClientConnectorError, OSError)):
            async with http.get(f"http://127.0.0.1:{port}/health"):
                pass
