import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token, get_password_hash
from app.models.execution import Execution, ExecutionStatus
from app.models.user import User, UserRole
from app.models.workflow import Workflow, WorkflowStatus


@pytest.mark.asyncio
async def test_user_cannot_cancel_another_users_execution(
    client: AsyncClient, db_session: AsyncSession, test_user: User
):
    workflow = Workflow(user_id=test_user.id, name="Owner WF", status=WorkflowStatus.ACTIVE)
    db_session.add(workflow)
    await db_session.commit()
    execution = Execution(
        workflow_id=workflow.id, status=ExecutionStatus.RUNNING, triggered_by="manual"
    )
    db_session.add(execution)
    await db_session.commit()

    other = User(
        email=f"other_{uuid.uuid4().hex[:8]}@example.com",
        full_name="Other User",
        hashed_password=get_password_hash("password123"),
        role=UserRole.USER,
    )
    db_session.add(other)
    await db_session.commit()
    other_headers = {"Authorization": f"Bearer {create_access_token(subject=str(other.id))}"}

    response = await client.post(f"/api/v1/executions/{execution.id}/cancel", headers=other_headers)
    assert response.status_code == 404

    await db_session.refresh(execution)
    assert execution.status == ExecutionStatus.RUNNING
