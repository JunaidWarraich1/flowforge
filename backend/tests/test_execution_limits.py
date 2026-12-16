import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.engine.executor as executor_module
from app.core.config import settings
from app.models.execution import (
    Execution,
    ExecutionStatus,
    NodeExecution,
    NodeExecutionStatus,
)
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStatus
from app.schemas.workflow import MAX_GRAPH_EDGES, MAX_GRAPH_NODES
from app.services.engine import runner
from app.services.engine.executor import WorkflowExecutor
from tests.test_execution_cancellation import make_execution


async def make_workflow(db_session: AsyncSession, user: User) -> Workflow:
    workflow = Workflow(
        user_id=user.id,
        name="Limits Test",
        graph={"nodes": [{"id": "A", "type": "log"}], "edges": []},
        status=WorkflowStatus.ACTIVE,
    )
    db_session.add(workflow)
    await db_session.commit()
    return workflow


async def add_active_executions(
    db_session: AsyncSession,
    workflow: Workflow,
    count: int,
    age: timedelta = timedelta(0),
) -> None:
    for _ in range(count):
        db_session.add(
            Execution(
                workflow_id=workflow.id,
                status=ExecutionStatus.RUNNING,
                created_at=datetime.now(UTC) - age,
            )
        )
    await db_session.commit()


async def trigger(client: AsyncClient, headers: dict, workflow: Workflow):
    response = await client.post(f"/api/v1/workflows/{workflow.id}/execute", headers=headers)
    await asyncio.sleep(0.2)  # let the background run finish
    return response


@pytest.fixture(autouse=True)
def roomy_global_limit(monkeypatch):
    monkeypatch.setattr(settings, "MAX_CONCURRENT_EXECUTIONS", 10_000)


@pytest.mark.asyncio
async def test_user_at_the_active_limit_gets_429(
    monkeypatch, client, auth_headers, db_session, test_user
):
    monkeypatch.setattr(settings, "MAX_ACTIVE_EXECUTIONS_PER_USER", 2)
    workflow = await make_workflow(db_session, test_user)
    await add_active_executions(db_session, workflow, 2)

    response = await trigger(client, auth_headers, workflow)

    assert response.status_code == 429
    assert "Too many active executions" in response.json()["detail"]


@pytest.mark.asyncio
async def test_user_below_the_active_limit_can_trigger(
    monkeypatch, client, auth_headers, db_session, test_user
):
    monkeypatch.setattr(settings, "MAX_ACTIVE_EXECUTIONS_PER_USER", 2)
    workflow = await make_workflow(db_session, test_user)
    await add_active_executions(db_session, workflow, 1)

    assert (await trigger(client, auth_headers, workflow)).status_code == 201


@pytest.mark.asyncio
async def test_old_stuck_executions_do_not_count(
    monkeypatch, client, auth_headers, db_session, test_user
):
    monkeypatch.setattr(settings, "MAX_ACTIVE_EXECUTIONS_PER_USER", 2)
    workflow = await make_workflow(db_session, test_user)
    await add_active_executions(db_session, workflow, 2, age=timedelta(days=1))

    assert (await trigger(client, auth_headers, workflow)).status_code == 201


@pytest.mark.asyncio
async def test_other_users_executions_do_not_count_against_me(
    monkeypatch, client, auth_headers, db_session, test_user, admin_user
):
    monkeypatch.setattr(settings, "MAX_ACTIVE_EXECUTIONS_PER_USER", 2)
    admins_workflow = await make_workflow(db_session, admin_user)
    await add_active_executions(db_session, admins_workflow, 2)
    my_workflow = await make_workflow(db_session, test_user)

    assert (await trigger(client, auth_headers, my_workflow)).status_code == 201


@pytest.mark.asyncio
async def test_global_limit_returns_429_when_server_is_busy(
    monkeypatch, client, auth_headers, db_session, test_user
):
    workflow = await make_workflow(db_session, test_user)
    active_now = await runner.count_active_executions(db_session)

    monkeypatch.setattr(settings, "MAX_CONCURRENT_EXECUTIONS", active_now)
    busy = await trigger(client, auth_headers, workflow)
    assert busy.status_code == 429
    assert "busy" in busy.json()["detail"]

    monkeypatch.setattr(settings, "MAX_CONCURRENT_EXECUTIONS", active_now + 1)
    assert (await trigger(client, auth_headers, workflow)).status_code == 201


def graph_with(nodes: int, edges: int = 0) -> dict:
    return {
        "nodes": [{"id": f"n{i}", "type": "log"} for i in range(nodes)],
        "edges": [{"id": f"e{i}", "source": "n0", "target": "n1"} for i in range(edges)],
    }


@pytest.mark.asyncio
async def test_graph_size_limits_on_create(client, auth_headers):
    ok = await client.post(
        "/api/v1/workflows",
        json={"name": "Max nodes", "graph": graph_with(MAX_GRAPH_NODES, MAX_GRAPH_EDGES)},
        headers=auth_headers,
    )
    too_many_nodes = await client.post(
        "/api/v1/workflows",
        json={"name": "Too many nodes", "graph": graph_with(MAX_GRAPH_NODES + 1)},
        headers=auth_headers,
    )
    too_many_edges = await client.post(
        "/api/v1/workflows",
        json={"name": "Too many edges", "graph": graph_with(2, MAX_GRAPH_EDGES + 1)},
        headers=auth_headers,
    )

    assert ok.status_code == 201
    assert too_many_nodes.status_code == 422
    assert too_many_edges.status_code == 422


@pytest.mark.asyncio
async def test_graph_size_limit_on_update(client, auth_headers):
    created = await client.post("/api/v1/workflows", json={"name": "Small"}, headers=auth_headers)
    workflow_id = created.json()["id"]

    response = await client.put(
        f"/api/v1/workflows/{workflow_id}",
        json={"graph": graph_with(MAX_GRAPH_NODES + 1)},
        headers=auth_headers,
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_slow_execution_is_failed_after_the_timeout(
    monkeypatch, db_session: AsyncSession, test_user: User
):
    execution = await make_execution(db_session, test_user, ["A"])
    executor = WorkflowExecutor(execution_id=execution.id)

    class SlowHandler:
        async def execute(self, input_data, config):
            await asyncio.sleep(5)
            return {}

    monkeypatch.setattr(executor_module, "get_node_handler", lambda node_type: SlowHandler())

    await executor.run_with_timeout(0.1)

    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.FAILED
    assert "timed out" in execution.error
    node_rows = (
        (
            await db_session.execute(
                select(NodeExecution).where(NodeExecution.execution_id == execution.id)
            )
        )
        .scalars()
        .all()
    )
    assert [row.status for row in node_rows] == [NodeExecutionStatus.FAILED]


@pytest.mark.asyncio
async def test_unexpected_crash_marks_the_execution_failed(
    db_session: AsyncSession, test_user: User
):
    execution = await make_execution(db_session, test_user, ["A"])
    executor = WorkflowExecutor(execution_id=execution.id)

    async def crash():
        raise RuntimeError("database exploded")

    executor.run = crash

    await executor.run_with_timeout(5)

    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.FAILED
    assert execution.error == "Internal error: RuntimeError"


@pytest.mark.asyncio
async def test_running_tasks_are_kept_referenced_until_they_finish(
    db_session: AsyncSession, test_user: User
):
    execution = await make_execution(db_session, test_user, ["A"])

    task = runner.launch_execution(execution.id)
    assert task in runner.background_tasks

    await task
    await asyncio.sleep(0)
    assert task not in runner.background_tasks
