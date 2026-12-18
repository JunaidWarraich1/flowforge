import asyncio

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.engine.executor as executor_module
from app.models.execution import ExecutionStatus
from app.models.user import User
from app.services.engine import runner
from tests.test_execution_cancellation import make_execution


@pytest.mark.asyncio
async def test_cancel_endpoint_stops_the_running_node(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    auth_headers: dict,
    monkeypatch,
):
    """The API must not say 'cancelled' while the node keeps working."""
    effects: list[str] = []
    node_started = asyncio.Event()

    class SlowHandler:
        async def execute(self, input_data, config):
            node_started.set()
            await asyncio.sleep(0.3)
            effects.append("side effect after cancel")
            return {}

    monkeypatch.setattr(executor_module, "get_node_handler", lambda node_type: SlowHandler())
    execution = await make_execution(db_session, test_user, ["A"])

    runner.launch_execution(execution.id)
    await asyncio.wait_for(node_started.wait(), timeout=5)

    response = await client.post(f"/api/v1/executions/{execution.id}/cancel", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"

    await asyncio.sleep(0.5)  # longer than the node would have needed to finish
    assert effects == []
    assert execution.id not in runner.running_tasks
    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.CANCELLED
