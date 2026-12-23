from fastapi import APIRouter, Depends
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.execution import Execution, ExecutionStatus
from app.models.user import User, UserRole
from app.models.workflow import Workflow, WorkflowStatus
from app.schemas.execution import DashboardStatsResponse, ExecutionSummary

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _duration_ms(dialect: str) -> ColumnElement:
    """Milliseconds between start and finish. Date arithmetic differs per database."""
    if dialect == "postgresql":
        return func.extract("epoch", Execution.finished_at - Execution.started_at) * 1000
    return (func.julianday(Execution.finished_at) - func.julianday(Execution.started_at)) * 86400000


@router.get(
    "/stats",
    response_model=DashboardStatsResponse,
    summary="Get aggregated dashboard metrics and execution health",
)
async def get_dashboard_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DashboardStatsResponse:
    # Regular users only count their own rows; admins count everything.
    owner_filter = []
    if current_user.role != UserRole.ADMIN:
        owner_filter.append(Workflow.user_id == current_user.id)

    # 1. Workflow counts
    wf_res = await db.execute(
        select(Workflow.status, func.count(Workflow.id))
        .where(*owner_filter)
        .group_by(Workflow.status)
    )
    workflow_counts = dict(wf_res.all())
    total_workflows = sum(workflow_counts.values())
    active_workflows = workflow_counts.get(WorkflowStatus.ACTIVE, 0)

    # 2. Execution counts and average duration, calculated by the database
    exec_res = await db.execute(
        select(Execution.status, func.count(Execution.id))
        .join(Workflow, Execution.workflow_id == Workflow.id)
        .where(*owner_filter)
        .group_by(Execution.status)
    )
    execution_counts = dict(exec_res.all())
    total_executions = sum(execution_counts.values())
    successful_executions = execution_counts.get(ExecutionStatus.COMPLETED, 0)
    failed_executions = execution_counts.get(ExecutionStatus.FAILED, 0)

    avg_res = await db.execute(
        select(func.avg(_duration_ms(db.get_bind().dialect.name)))
        .select_from(Execution)
        .join(Workflow, Execution.workflow_id == Workflow.id)
        .where(Execution.status == ExecutionStatus.COMPLETED, *owner_filter)
    )
    avg_execution_time_ms = round(float(avg_res.scalar_one() or 0), 2)

    # 3. Last 10 recent executions
    recent_executions: list[ExecutionSummary] = []
    recent_res = await db.execute(
        select(Execution, Workflow.name)
        .join(Workflow, Execution.workflow_id == Workflow.id)
        .where(*owner_filter)
        .order_by(Execution.created_at.desc())
        .limit(10)
    )
    for ex, wf_name in recent_res.all():
        dur_ms = None
        if ex.started_at and ex.finished_at:
            dur_ms = int((ex.finished_at - ex.started_at).total_seconds() * 1000)

        recent_executions.append(
            ExecutionSummary(
                id=ex.id,
                workflow_id=ex.workflow_id,
                workflow_name=wf_name,
                status=ex.status,
                triggered_by=ex.triggered_by,
                started_at=ex.started_at,
                finished_at=ex.finished_at,
                duration_ms=dur_ms,
                error=ex.error,
                created_at=ex.created_at,
            )
        )

    return DashboardStatsResponse(
        total_workflows=total_workflows,
        active_workflows=active_workflows,
        total_executions=total_executions,
        successful_executions=successful_executions,
        failed_executions=failed_executions,
        avg_execution_time_ms=avg_execution_time_ms,
        recent_executions=recent_executions,
    )
