import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.execution import Execution, ExecutionStatus
from app.models.workflow import Workflow
from app.services.engine.executor import WorkflowExecutor

# asyncio only keeps a weak reference to a task, so a task nobody else holds can be
# garbage collected while it is still running. Keep every running task in this set.
background_tasks: set[asyncio.Task[None]] = set()

# Tasks by execution id, so a cancel request can stop the right one.
# This only covers runs started by this process.
running_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}


def launch_execution(execution_id: uuid.UUID) -> asyncio.Task[None]:
    """Start an execution in the background with the configured timeout."""
    executor = WorkflowExecutor(execution_id=execution_id)
    task = asyncio.create_task(executor.run_with_timeout(settings.EXECUTION_TIMEOUT_SECONDS))
    background_tasks.add(task)
    running_tasks[execution_id] = task
    task.add_done_callback(background_tasks.discard)
    task.add_done_callback(lambda _: running_tasks.pop(execution_id, None))
    return task


async def stop_execution(execution_id: uuid.UUID, wait_seconds: float = 10) -> bool:
    """Cancel a running execution. Return False if it has not stopped in time."""
    task = running_tasks.get(execution_id)
    if task is None:
        return True
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=wait_seconds)
    return task in done


_slot_lock = asyncio.Lock()


@asynccontextmanager
async def execution_slot(db: AsyncSession) -> AsyncIterator[None]:
    """Make the limit check and the insert one step. Commit inside this block.

    PostgreSQL holds the lock until that commit, across all server processes.
    Other databases are only protected within one process.
    """
    async with _slot_lock:
        if db.get_bind().dialect.name == "postgresql":
            await db.execute(text("SELECT pg_advisory_xact_lock(727001)"))
        yield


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
