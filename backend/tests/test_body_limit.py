import json

import pytest
from httpx import AsyncClient

from app.core.config import settings

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def small_limit(monkeypatch):
    monkeypatch.setattr(settings, "MAX_REQUEST_BODY_BYTES", 4096)


async def test_normal_request_is_not_affected(client: AsyncClient, auth_headers):
    response = await client.post("/api/v1/workflows", json={"name": "small"}, headers=auth_headers)
    assert response.status_code == 201


async def test_request_declaring_a_huge_body_gets_413(client: AsyncClient, auth_headers):
    response = await client.post(
        "/api/v1/workflows",
        json={"name": "big", "description": "d" * 4500},  # body is over 4096 bytes
        headers=auth_headers,
    )
    assert response.status_code == 413
    assert "too large" in response.json()["detail"].lower()


async def test_body_without_content_length_is_stopped_while_reading(
    client: AsyncClient, auth_headers
):
    async def chunks():
        # sent in pieces with no Content-Length header, so only the byte count can stop it
        yield b'{"name": "streamed", "description": "'
        for _ in range(10):
            yield b"x" * 1000
        yield b'"}'

    response = await client.post(
        "/api/v1/workflows",
        content=chunks(),
        headers={**auth_headers, "content-type": "application/json"},
    )
    assert response.status_code == 413


async def test_oversized_request_never_reaches_the_database(client: AsyncClient, auth_headers):
    await client.post(
        "/api/v1/workflows", json={"name": "big", "description": "d" * 4500}, headers=auth_headers
    )
    listing = await client.get("/api/v1/workflows", headers=auth_headers)
    assert listing.json()["total"] == 0


async def test_413_answer_has_cors_headers_for_the_allowed_origin(
    client: AsyncClient, auth_headers
):
    origin = settings.BACKEND_CORS_ORIGINS[0]
    response = await client.post(
        "/api/v1/workflows",
        content=json.dumps({"name": "x", "description": "d" * 5000}),
        headers={**auth_headers, "content-type": "application/json", "origin": origin},
    )
    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == origin


async def test_limit_is_read_from_settings(client: AsyncClient, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "MAX_REQUEST_BODY_BYTES", 1_000_000)
    response = await client.post(
        "/api/v1/workflows", json={"name": "big", "description": "d" * 4500}, headers=auth_headers
    )
    assert response.status_code == 201


async def test_declared_size_is_checked_before_the_body_is_read(client: AsyncClient, auth_headers):
    # The header claims a huge body while the real body is tiny, so only the early
    # Content-Length check can refuse this request.
    response = await client.post(
        "/api/v1/workflows",
        content=b'{"name": "tiny"}',
        headers={**auth_headers, "content-type": "application/json", "content-length": "999999"},
    )
    assert response.status_code == 413
