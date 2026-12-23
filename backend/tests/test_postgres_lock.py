import asyncio

import pytest
from sqlalchemy import text

from app.services.engine.runner import execution_slot
from tests.conftest import TEST_DATABASE_URL, TestingSessionLocal

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL.startswith("postgresql"), reason="needs PostgreSQL"
)


@pytest.mark.asyncio
async def test_execution_slot_waits_for_a_lock_held_by_another_process():
    entered = asyncio.Event()

    async def take_slot():
        async with TestingSessionLocal() as session:
            async with execution_slot(session):
                entered.set()
                await session.commit()

    async with TestingSessionLocal() as other_process:
        # The same lock number another server process would hold.
        await other_process.execute(text("SELECT pg_advisory_xact_lock(727001)"))
        task = asyncio.create_task(take_slot())
        await asyncio.sleep(0.5)
        assert not entered.is_set()
        await other_process.commit()

    await asyncio.wait_for(task, timeout=5)
    assert entered.is_set()
