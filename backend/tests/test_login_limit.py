import pytest

from app.core import login_limit
from app.core.config import settings


@pytest.fixture(autouse=True)
def clean_limiter():
    login_limit.reset()
    yield
    login_limit.reset()


async def _login(client, email, password):
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


@pytest.mark.asyncio
async def test_login_is_blocked_after_too_many_failures(client, test_user):
    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        assert (await _login(client, test_user.email, "wrong-password")).status_code == 401

    blocked = await _login(client, test_user.email, "password123")

    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0


@pytest.mark.asyncio
async def test_successful_login_clears_the_count(client, test_user):
    for _ in range(2):
        for _ in range(settings.LOGIN_MAX_ATTEMPTS - 1):
            await _login(client, test_user.email, "wrong-password")
        assert (await _login(client, test_user.email, "password123")).status_code == 200


def test_block_ends_after_the_window(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(login_limit.time, "monotonic", lambda: now[0])
    key = ("a@example.com", "1.2.3.4")
    for _ in range(settings.LOGIN_MAX_ATTEMPTS):
        assert login_limit.register_attempt(key) == 0
    assert login_limit.register_attempt(key) > 0

    now[0] += settings.LOGIN_WINDOW_SECONDS + 1

    assert login_limit.register_attempt(key) == 0
