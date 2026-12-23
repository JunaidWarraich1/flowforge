import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

import app.services.engine.executor as executor_module
from app.models.execution import Execution, ExecutionStatus, NodeExecutionStatus
from app.models.workflow import Workflow, WorkflowStatus
from app.services.engine.executor import WorkflowExecutor
from app.services.engine.nodes.base import MAX_INTERPOLATED_LENGTH, interpolate_template

DOUBLE = {"mappings": [{"source": "$", "target": "a"}, {"source": "$", "target": "b"}]}


async def run_chain(db_session, user, length, config):
    nodes = [
        {"id": f"n{i}", "type": "transform", "data": {"config": config}} for i in range(length)
    ]
    edges = [{"id": f"e{i}", "source": f"n{i}", "target": f"n{i + 1}"} for i in range(length - 1)]
    workflow = Workflow(
        user_id=user.id,
        name="chain",
        graph={"nodes": nodes, "edges": edges},
        status=WorkflowStatus.ACTIVE,
    )
    db_session.add(workflow)
    await db_session.commit()
    execution = Execution(
        workflow_id=workflow.id,
        status=ExecutionStatus.PENDING,
        triggered_by="manual",
        input_data={"x": "a" * 10},
    )
    db_session.add(execution)
    await db_session.commit()

    await WorkflowExecutor(execution.id).run()

    stmt = (
        select(Execution)
        .options(selectinload(Execution.node_executions))
        .where(Execution.id == execution.id)
        .execution_options(populate_existing=True)
    )
    return (await db_session.execute(stmt)).scalar_one()


@pytest.mark.asyncio
async def test_doubling_transform_chain_fails_instead_of_growing(db_session, test_user):
    execution = await run_chain(db_session, test_user, 22, DOUBLE)

    assert execution.status == ExecutionStatus.FAILED
    assert f"limit is {executor_module.MAX_NODE_OUTPUT_SIZE} values" in execution.error
    failed = [n for n in execution.node_executions if n.status == NodeExecutionStatus.FAILED]
    assert len(failed) == 1
    assert failed[0].output_data is None
    assert len(execution.node_executions) < 22


@pytest.mark.asyncio
async def test_run_total_is_capped(db_session, test_user, monkeypatch):
    monkeypatch.setattr(executor_module, "MAX_RUN_OUTPUT_SIZE", 40)

    execution = await run_chain(db_session, test_user, 5, {})

    assert execution.status == ExecutionStatus.FAILED
    assert "Run output is too large" in execution.error


def test_template_expansion_is_capped():
    data = {"x": "a" * 1_000_000}
    assert len(interpolate_template("{$.x}" * 4, data)) == 4_000_000
    with pytest.raises(ValueError, match=str(MAX_INTERPOLATED_LENGTH)):
        interpolate_template("{$.x}" * 6, data)
