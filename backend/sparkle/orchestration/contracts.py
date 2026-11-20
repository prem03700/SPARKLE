"""Versioned, strict contracts for durable multi-agent workflows."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "1.0.0"


class TaskState(StrEnum):
    CREATED = "CREATED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    CANCELLED = "CANCELLED"
    ABANDONED = "ABANDONED"


TERMINAL_STATES = {TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED, TaskState.ABANDONED}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Budget(StrictModel):
    max_runtime_seconds: int = Field(default=120, ge=1, le=1800)
    max_inference_tokens: int = Field(default=8192, ge=1, le=100000)
    max_tasks: int = Field(default=20, ge=1, le=100)
    max_delegation_depth: int = Field(default=3, ge=0, le=8)
    max_retries: int = Field(default=2, ge=0, le=5)


class MemoryAccessRequest(StrictModel):
    """Explicit per-workflow request to attach grant-authorized memory context."""
    scope: str = Field(default="personal", min_length=1, max_length=80)
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=5, ge=1, le=20)


class MemoryProposalRequest(StrictModel):
    """Explicit permission request for agent-generated proposals; never implies approval."""
    scope: str = Field(default="personal", min_length=1, max_length=80)
    max_proposals: int = Field(default=3, ge=1, le=5)


class ActionProposalRequest(StrictModel):
    """Explicit user opt-in for bounded agent action proposals; never execution."""
    workspace_id: str = Field(min_length=1, max_length=64)
    max_proposals: int = Field(default=2, ge=1, le=3)


class TaskSubmission(StrictModel):
    goal: str = Field(min_length=5, max_length=12000)
    context: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(default=5, ge=1, le=10)
    budget: Budget = Field(default_factory=Budget)
    idempotency_key: str = Field(default_factory=lambda: str(uuid4()), min_length=8, max_length=128)
    requested_capabilities: list[str] = Field(default_factory=list, max_length=20)
    memory_access: MemoryAccessRequest | None = None
    memory_proposals: MemoryProposalRequest | None = None
    action_proposals: ActionProposalRequest | None = None

    @model_validator(mode="after")
    def protect_internal_context_namespace(self):
        if "authorized_memory_context" in self.context:
            raise ValueError("context key 'authorized_memory_context' is reserved")
        return self


class TaskContract(StrictModel):
    contract_version: str = CONTRACT_VERSION
    task_id: UUID = Field(default_factory=uuid4)
    workflow_id: UUID
    parent_task_id: UUID | None = None
    agent_id: str
    objective: str = Field(min_length=1, max_length=4000)
    input: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[UUID] = Field(default_factory=list)
    depth: int = Field(default=0, ge=0, le=8)
    idempotency_key: str
    budget: Budget = Field(default_factory=Budget)
    correlation_id: UUID
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TaskResult(StrictModel):
    task_id: UUID
    agent_id: str
    status: str
    output: dict[str, Any] = Field(default_factory=dict)
    summary: str = Field(default="", max_length=8000)
    evidence: list[str] = Field(default_factory=list)
    attempt: int = 1
    duration_ms: int = 0


class WorkflowResponse(StrictModel):
    workflow_id: UUID
    state: TaskState
    goal: str
    tasks: list[dict[str, Any]]
    result: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class PlannedSubtask(StrictModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    agent_id: str = Field(min_length=2, max_length=80)
    objective: str = Field(min_length=5, max_length=4000)
    depends_on: list[str] = Field(default_factory=list, max_length=100)
    depth: int = Field(default=0, ge=0, le=8)


class TaskPlan(StrictModel):
    contract_version: str = CONTRACT_VERSION
    goal: str = Field(min_length=5, max_length=12000)
    subtasks: list[PlannedSubtask] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_graph(self):
        graph = {task.id: task.depends_on for task in self.subtasks}
        if len(graph) != len(self.subtasks):
            raise ValueError("duplicate planned task id")
        for dependencies in graph.values():
            if any(dep not in graph for dep in dependencies):
                raise ValueError("planned task references unknown dependency")
        visiting, visited = set(), set()

        def visit(node):
            if node in visiting:
                raise ValueError("planned task dependency cycle")
            if node in visited:
                return
            visiting.add(node)
            for dependency in graph[node]:
                visit(dependency)
            visiting.remove(node)
            visited.add(node)

        for node in graph:
            visit(node)
        return self
