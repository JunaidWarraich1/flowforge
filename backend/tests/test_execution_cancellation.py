from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.engine.executor as executor_module
from app.models.execution import Execution, ExecutionStatus, NodeExecution
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStatus
from app.services.engine.executor import WorkflowExecutor


async def make_execution(
    db_session: AsyncSession,
    user: User,
    node_ids: list[str],
    status: ExecutionStatus = ExecutionStatus.PENDING,
) -> Execution:
    """Create a workflow with a straight chain of log nodes and one execution."""
    nodes = [{"id": node_id, "type": "log"} for node_id in node_ids]
    edges = [
        {"id": f"e{i}", "source": node_ids[i], "target": node_ids[i + 1]}
        for i in range(len(node_ids) - 1)
    ]
    workflow = Workflow(
        user_id=user.id,
        name="Cancellation Engine Test",
        graph={"nodes": nodes, "edges": edges},
        status=WorkflowStatus.ACTIVE,
    )
    db_session.add(workflow)
    await db_session.commit()

    execution = Execution(workflow_id=workflow.id, status=status, input_data={})
    db_session.add(execution)
    await db_session.commit()
    return execution


def cancel_while_node_runs(monkeypatch, executor: WorkflowExecutor, fail: bool = False) -> None:
    """Every node handler cancels the execution (like the cancel endpoint does)."""

    class CancellingHandler:
        async def execute(self, input_data, config):
            async with executor.session_factory() as session:
                result = await session.execute(
                    select(Execution).where(Execution.id == executor.execution_id)
                )
                row = result.scalar_one()
                row.status = ExecutionStatus.CANCELLED
                row.finished_at = datetime.now(UTC)
                await session.commit()
            if fail:
                raise RuntimeError("boom")
            return {}

    monkeypatch.setattr(executor_module, "get_node_handler", lambda node_type: CancellingHandler())


async def node_ids_that_ran(db_session: AsyncSession, execution: Execution) -> list[str]:
    result = await db_session.execute(
        select(NodeExecution.node_id).where(NodeExecution.execution_id == execution.id)
    )
    return sorted(result.scalars().all())


@pytest.mark.asyncio
async def test_cancel_stops_before_the_next_node(
    monkeypatch, db_session: AsyncSession, test_user: User
):
    execution = await make_execution(db_session, test_user, ["A", "B", "C"])
    executor = WorkflowExecutor(execution_id=execution.id)
    cancel_while_node_runs(monkeypatch, executor)

    await executor.run()

    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.CANCELLED
    assert await node_ids_that_ran(db_session, execution) == ["A"]


@pytest.mark.asyncio
async def test_cancel_during_last_node_is_not_overwritten_by_completed(
    monkeypatch, db_session: AsyncSession, test_user: User
):
    execution = await make_execution(db_session, test_user, ["A"])
    executor = WorkflowExecutor(execution_id=execution.id)
    cancel_while_node_runs(monkeypatch, executor)

    await executor.run()

    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.CANCELLED
    assert execution.error is None


@pytest.mark.asyncio
async def test_cancel_then_node_error_is_not_overwritten_by_failed(
    monkeypatch, db_session: AsyncSession, test_user: User
):
    execution = await make_execution(db_session, test_user, ["A"])
    executor = WorkflowExecutor(execution_id=execution.id)
    cancel_while_node_runs(monkeypatch, executor, fail=True)

    await executor.run()

    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.CANCELLED
    assert execution.error is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "terminal_status",
    [ExecutionStatus.COMPLETED, ExecutionStatus.FAILED, ExecutionStatus.CANCELLED],
)
@pytest.mark.parametrize("finisher", ["_complete_execution", "_fail_execution"])
async def test_terminal_status_is_never_overwritten(
    db_session: AsyncSession, test_user: User, terminal_status: ExecutionStatus, finisher: str
):
    execution = await make_execution(db_session, test_user, ["A"], status=terminal_status)
    executor = WorkflowExecutor(execution_id=execution.id)

    if finisher == "_fail_execution":
        await executor._fail_execution("late error")
    else:
        await executor._complete_execution()

    await db_session.refresh(execution)
    assert execution.status == terminal_status
    assert execution.error is None
