import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.api.v1.endpoints.workflows as workflows_module
from app.models.execution import Execution, ExecutionStatus, NodeExecution
from app.models.user import User
from app.models.workflow import Workflow
from app.services.engine.executor import WorkflowExecutor
from tests.test_execution_cancellation import make_execution

NEW_GRAPH = {"nodes": [{"id": "X", "type": "log"}, {"id": "Y", "type": "log"}], "edges": []}


async def trigger_without_running(
    client: AsyncClient, headers: dict, workflow: Workflow, monkeypatch
) -> uuid.UUID:
    """Trigger a run but do not start it, so it stays pending."""
    monkeypatch.setattr(workflows_module, "launch_execution", lambda execution_id: None)
    response = await client.post(f"/api/v1/workflows/{workflow.id}/execute", headers=headers)
    assert response.status_code == 201
    return uuid.UUID(response.json()["id"])


async def node_ids_for(db_session: AsyncSession, execution_id) -> list[str]:
    result = await db_session.execute(
        select(NodeExecution.node_id).where(NodeExecution.execution_id == execution_id)
    )
    return sorted(result.scalars().all())


@pytest.mark.asyncio
async def test_trigger_saves_a_copy_of_the_graph(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    auth_headers: dict,
    monkeypatch,
):
    execution = await make_execution(db_session, test_user, ["A", "B"])
    workflow = await db_session.get(Workflow, execution.workflow_id)

    execution_id = await trigger_without_running(client, auth_headers, workflow, monkeypatch)

    saved = await db_session.get(Execution, execution_id)
    assert saved.graph_snapshot == workflow.graph
    assert {node["id"] for node in saved.graph_snapshot["nodes"]} == {"A", "B"}


@pytest.mark.asyncio
async def test_editing_a_workflow_while_a_run_is_pending_does_not_change_the_run(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    auth_headers: dict,
    monkeypatch,
):
    execution = await make_execution(db_session, test_user, ["A", "B"])
    workflow = await db_session.get(Workflow, execution.workflow_id)
    execution_id = await trigger_without_running(client, auth_headers, workflow, monkeypatch)

    # Edit the workflow after the run was triggered but before it starts.
    response = await client.put(
        f"/api/v1/workflows/{workflow.id}", headers=auth_headers, json={"graph": NEW_GRAPH}
    )
    assert response.status_code == 200

    await WorkflowExecutor(execution_id).run()

    saved = await db_session.get(Execution, execution_id)
    await db_session.refresh(saved)
    assert saved.status == ExecutionStatus.COMPLETED
    assert await node_ids_for(db_session, execution_id) == ["A", "B"]


@pytest.mark.asyncio
async def test_run_without_a_snapshot_uses_the_current_graph(
    db_session: AsyncSession, test_user: User
):
    """Rows created before the snapshot column existed still run."""
    execution = await make_execution(db_session, test_user, ["A"])
    assert execution.graph_snapshot is None

    await WorkflowExecutor(execution.id).run()

    assert await node_ids_for(db_session, execution.id) == ["A"]
