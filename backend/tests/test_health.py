import pytest
from httpx import AsyncClient

import app.main as main_module


class _BrokenEngine:
    def connect(self):
        raise RuntimeError("could not connect to server at db-host.internal as user secret_user")


@pytest.mark.asyncio
async def test_health_ok(client: AsyncClient):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_health_does_not_leak_database_error_details(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(main_module, "engine", _BrokenEngine())
    response = await client.get("/health")
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database_status"] == "unreachable"
    assert "db-host.internal" not in response.text
    assert "secret_user" not in response.text
