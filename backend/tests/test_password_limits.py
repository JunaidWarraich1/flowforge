import uuid

import pytest
from httpx import AsyncClient

from app.core.security import MAX_PASSWORD_BYTES, get_password_hash, verify_password

pytestmark = pytest.mark.asyncio

EXACT_72_BYTES = "a" * 72
EXACT_72_BYTES_ACCENTED = "é" * 36  # 36 letters, 2 bytes each


async def register(client: AsyncClient, email: str, password: str):
    return await client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Pw Tester", "password": password},
    )


async def login(client: AsyncClient, email: str, password: str):
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


@pytest.mark.parametrize("password", [EXACT_72_BYTES, EXACT_72_BYTES_ACCENTED])
async def test_password_of_exactly_72_bytes_is_accepted(client: AsyncClient, password: str):
    email = f"edge_{uuid.uuid4().hex[:8]}@example.com"
    assert (await register(client, email, password)).status_code == 201
    assert (await login(client, email, password)).status_code == 200


@pytest.mark.parametrize(
    "password",
    ["a" * 73, "é" * 37],  # 73 plain letters, and 37 letters that are 74 bytes
)
async def test_password_over_72_bytes_is_rejected_at_registration(
    client: AsyncClient, password: str
):
    response = await register(client, "toolong@example.com", password)
    assert response.status_code == 422
    assert str(MAX_PASSWORD_BYTES) in response.text


async def test_login_checks_the_whole_password_not_just_the_first_72_bytes(client: AsyncClient):
    await register(client, "whole@example.com", EXACT_72_BYTES)
    # bcrypt alone would cut this to the same first 72 bytes and let it in
    assert (await login(client, "whole@example.com", EXACT_72_BYTES + "x")).status_code == 401


async def test_login_with_a_huge_password_is_401_not_a_server_error(client: AsyncClient):
    await register(client, "huge@example.com", EXACT_72_BYTES)
    assert (await login(client, "huge@example.com", "x" * 5000)).status_code == 401
    assert (await login(client, "nobody@example.com", "x" * 5000)).status_code == 401


def test_password_helpers_refuse_long_passwords():
    assert verify_password("a" * 73, get_password_hash("short-password")) is False
    with pytest.raises(ValueError):
        get_password_hash("a" * 73)
