import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.security import create_access_token
from app.models.execution import Execution, ExecutionStatus
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStatus


async def make_user(db_session) -> tuple[User, dict]:
    user = User(email=f"{uuid.uuid4().hex}@example.com", full_name="U", hashed_password="unused")
    db_session.add(user)
    await db_session.commit()
    return user, {"Authorization": f"Bearer {create_access_token(subject=str(user.id))}"}


async def add_workflow(db_session, user, status, runs):
    workflow = Workflow(user_id=user.id, name=f"wf-{user.id}", graph={}, status=status)
    db_session.add(workflow)
    await db_session.commit()
    start = datetime(2026, 1, 1, tzinfo=UTC)
    for number, (run_status, milliseconds) in enumerate(runs):
        db_session.add(
            Execution(
                workflow_id=workflow.id,
                status=run_status,
                triggered_by="manual",
                started_at=start,
                finished_at=start + timedelta(milliseconds=milliseconds),
                created_at=start + timedelta(minutes=number),
            )
        )
    await db_session.commit()
    return workflow


@pytest.mark.asyncio
async def test_dashboard_numbers_are_exact_and_per_user(client, db_session):
    user, headers = await make_user(db_session)
    other, _ = await make_user(db_session)
    done, failed = ExecutionStatus.COMPLETED, ExecutionStatus.FAILED
    await add_workflow(
        db_session,
        user,
        WorkflowStatus.ACTIVE,
        [(done, 1000), (done, 3000), (failed, 9000)] + [(failed, 1)] * 9,
    )
    await add_workflow(db_session, user, WorkflowStatus.DRAFT, [])
    await add_workflow(db_session, other, WorkflowStatus.ACTIVE, [(done, 50_000)])

    data = (await client.get("/api/v1/dashboard/stats", headers=headers)).json()

    assert data["total_workflows"] == 2
    assert data["active_workflows"] == 1
    assert data["total_executions"] == 12
    assert data["successful_executions"] == 2
    assert data["failed_executions"] == 10
    assert data["avg_execution_time_ms"] == pytest.approx(2000, abs=1)
    assert len(data["recent_executions"]) == 10
    assert {r["workflow_name"] for r in data["recent_executions"]} == {f"wf-{user.id}"}
    assert data["recent_executions"][0]["duration_ms"] == 1


@pytest.mark.asyncio
async def test_lists_hide_other_users_rows(client, db_session):
    user, headers = await make_user(db_session)
    other, _ = await make_user(db_session)
    mine = await add_workflow(db_session, user, WorkflowStatus.ACTIVE, [])
    await add_workflow(db_session, other, WorkflowStatus.ACTIVE, [(ExecutionStatus.FAILED, 1)])

    workflows = (await client.get("/api/v1/workflows", headers=headers)).json()
    runs = (await client.get("/api/v1/executions", headers=headers)).json()

    assert workflows["total"] == 1
    assert [w["id"] for w in workflows["items"]] == [str(mine.id)]
    assert runs["total"] == 0
    assert runs["items"] == []
