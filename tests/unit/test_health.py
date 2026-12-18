import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient

from main import handle_health


@pytest.mark.asyncio
async def test_health_endpoint():
    app = web.Application()
    app.router.add_get("/health", handle_health)
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    try:
        resp = await client.get("/health")
        assert resp.status == 200
        text = await resp.text()
        assert text == "OK"
    finally:
        await client.close()
