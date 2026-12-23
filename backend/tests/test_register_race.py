import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.asyncio


async def test_duplicate_email_found_only_at_commit_time_is_a_400_not_a_500(
    client: AsyncClient, monkeypatch
):
    """Two people registering the same email at once both pass the early check; the database
    unique index then refuses the second one. That must be a clean 400 answer."""

    async def commit_that_loses_the_race(self):
        raise IntegrityError(
            "INSERT INTO users", {}, Exception("UNIQUE constraint failed: users.email")
        )

    monkeypatch.setattr(AsyncSession, "commit", commit_that_loses_the_race)

    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "race@example.com", "full_name": "Racer", "password": "validpassword123"},
    )

    assert response.status_code == 400
    assert "already exists" in response.json()["detail"]
