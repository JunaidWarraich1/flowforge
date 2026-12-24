import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.models.workflow import WorkflowStatus


class NodeData(BaseModel):
    id: str
    type: str
    position: dict[str, Any] | None = None
    data: dict[str, Any] | None = None


class EdgeData(BaseModel):
    id: str
    source: str
    target: str
    sourceHandle: str | None = None
    targetHandle: str | None = None
    label: str | None = None


MAX_GRAPH_NODES = 100
MAX_GRAPH_EDGES = 300
MAX_NAME_LENGTH = 200  # same as the workflows.name column
MAX_DESCRIPTION_LENGTH = 5000


def _check_items(items: Any, model: type[BaseModel], kind: str) -> list:
    """Check every node or edge has the right shape and its own id."""
    if not isinstance(items, list):
        raise ValueError(f"Graph {kind}s must be a list")
    parsed = []
    seen: set[str] = set()
    for position, item in enumerate(items):
        try:
            value = model.model_validate(item)
        except ValidationError as error:
            field = ".".join(str(part) for part in error.errors()[0]["loc"]) or "value"
            raise ValueError(f"Invalid {kind} at position {position}: check {field}") from error
        if not value.id:
            raise ValueError(f"Invalid {kind} at position {position}: id is empty")
        if value.id in seen:
            raise ValueError(f"Two {kind}s have the same id: {value.id[:80]}")
        seen.add(value.id)
        parsed.append(value)
    return parsed


def check_graph(graph: dict[str, Any] | None) -> dict[str, Any] | None:
    if graph is None:
        return graph
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    if isinstance(nodes, list) and len(nodes) > MAX_GRAPH_NODES:
        raise ValueError(f"A workflow can have at most {MAX_GRAPH_NODES} nodes")
    if isinstance(edges, list) and len(edges) > MAX_GRAPH_EDGES:
        raise ValueError(f"A workflow can have at most {MAX_GRAPH_EDGES} edges")

    node_ids = {node.id for node in _check_items(nodes, NodeData, "node")}
    for edge in _check_items(edges, EdgeData, "edge"):
        if edge.source not in node_ids or edge.target not in node_ids:
            raise ValueError(f"Edge {edge.id[:80]} points to a node that does not exist")
    return graph


class WorkflowCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=MAX_NAME_LENGTH)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)
    graph: dict[str, Any] | None = None

    @field_validator("graph")
    @classmethod
    def validate_graph(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return check_graph(v)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Workflow name cannot be blank or whitespace-only")
        return cleaned


class WorkflowUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=MAX_NAME_LENGTH)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)
    status: WorkflowStatus | None = None
    graph: dict[str, Any] | None = None

    @field_validator("graph")
    @classmethod
    def validate_graph(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return check_graph(v)

    @field_validator("name")
    @classmethod
    def validate_name_if_present(cls, v: str | None) -> str | None:
        if v is not None:
            cleaned = v.strip()
            if not cleaned:
                raise ValueError("Workflow name cannot be blank or whitespace-only")
            return cleaned
        return v


class WorkflowSummary(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    status: WorkflowStatus
    version: int
    created_at: datetime
    updated_at: datetime
    node_count: int = 0

    model_config = ConfigDict(from_attributes=True)


class WorkflowResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    description: str | None = None
    status: WorkflowStatus
    graph: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class WorkflowListResponse(BaseModel):
    items: list[WorkflowSummary]
    total: int
    page: int
    pages: int
