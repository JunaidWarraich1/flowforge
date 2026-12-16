import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.execution import Execution, ExecutionStatus
from app.models.workflow import Workflow
from app.services.engine.executor import WorkflowExecutor

# asyncio only keeps a weak reference to a task, so a task nobody else holds can be
# garbage collected while it is still running. Keep every running task in this set.
background_tasks: set[asyncio.Task[None]] = set()


def launch_execution(execution_id: uuid.UUID) -> asyncio.Task[None]:
    """Start an execution in the background with the configured timeout."""
    executor = WorkflowExecutor(execution_id=execution_id)
    task = asyncio.create_task(executor.run_with_timeout(settings.EXECUTION_TIMEOUT_SECONDS))
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)
    return task


async def count_active_executions(db: AsyncSession, user_id: uuid.UUID | None = None) -> int:
    """Count pending and running executions, optionally only for one workflow owner.

    Rows older than twice the timeout are ignored: a process that died leaves its
    execution marked running forever, and that must not block the account for good.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=settings.EXECUTION_TIMEOUT_SECONDS * 2)
    stmt = select(func.count(Execution.id)).where(
        Execution.status.in_([ExecutionStatus.PENDING, ExecutionStatus.RUNNING]),
        Execution.created_at > cutoff,
    )
    if user_id is not None:
        stmt = stmt.join(Workflow, Execution.workflow_id == Workflow.id).where(
            Workflow.user_id == user_id
        )
    result = await db.execute(stmt)
    return result.scalar_one()
