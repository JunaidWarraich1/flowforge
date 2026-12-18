import asyncio

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.api.v1.endpoints.workflows as workflows_module
from app.api.deps import get_db
from app.core.config import settings
from app.core.security import create_access_token
from app.db.base import Base
from app.main import app
from app.models.user import User
from tests.test_execution_limits import make_workflow


@pytest.mark.asyncio
async def test_simultaneous_triggers_respect_the_user_limit(monkeypatch, client, tmp_path):
    # A file database gives every request its own connection, like production.
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'race.db'}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def separate_db():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = separate_db
    async with sessions() as session:
        user = User(email="race@example.com", full_name="Race", hashed_password="unused")
        session.add(user)
        await session.commit()
        workflow = await make_workflow(session, user)

    monkeypatch.setattr(settings, "MAX_ACTIVE_EXECUTIONS_PER_USER", 2)
    monkeypatch.setattr(settings, "MAX_CONCURRENT_EXECUTIONS", 10_000)
    monkeypatch.setattr(workflows_module, "launch_execution", lambda execution_id: None)
    headers = {"Authorization": f"Bearer {create_access_token(subject=str(user.id))}"}
    url = f"/api/v1/workflows/{workflow.id}/execute"

    responses = await asyncio.gather(*[client.post(url, headers=headers) for _ in range(8)])
    await engine.dispose()

    codes = sorted(r.status_code for r in responses)
    assert codes.count(429) == 6, codes
