"""Strict API contracts for user-controlled action governance."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from sparkle.common.types import ActorKind
from sparkle.execution.contracts import RiskClass


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActionProposalCreate(StrictModel):
    action_type: str = Field(min_length=3, max_length=64)
    adapter: str = Field(min_length=3, max_length=100)
    adapter_version: str | None = Field(default=None, max_length=32)
    parameters: dict = Field(default_factory=dict)
    rationale_summary: str = Field(default="", max_length=1000)
    expected_side_effects: list[str] = Field(default_factory=list, max_length=20)
    reversible: bool = True
    idempotency_key: str = Field(min_length=8, max_length=128)
    evidence_refs: list[str] = Field(default_factory=list, max_length=50)
    workspace_id: str | None = Field(default=None, min_length=1, max_length=64)


class ActionProposalRead(StrictModel):
    proposal_id: UUID
    actor_kind: ActorKind
    actor_id: str
    action_type: str
    adapter: str
    adapter_version: str
    proposal_digest: str
    risk_class: RiskClass
    requires_approval: bool
    status: Literal["pending_approval", "ready", "approved", "rejected", "expired", "executed"]
    parameters: dict
    rationale_summary: str
    expected_side_effects: list[str]
    reversible: bool
    idempotency_key: str
    workspace_id: str | None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    approval_id: UUID | None = None
    approval_expires_at: datetime | None = None


class CapabilityGrantCreate(StrictModel):
    actor_kind: Literal[ActorKind.AGENT]
    actor_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    capability: str = Field(min_length=3, max_length=80, pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
    reason: str = Field(default="", max_length=300)
    expires_at: datetime | None = None
    confirmed_by_user: Literal[True]


class CapabilityGrantRead(StrictModel):
    grant_id: UUID
    actor_kind: ActorKind
    actor_id: str
    capability: str
    granted_by: str
    reason: str
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    active: bool


class ApprovalDecision(StrictModel):
    proposal_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=500)
    expires_in_seconds: int = Field(default=300, ge=30, le=900)
    confirmed_by_user: Literal[True]


class ApprovalRead(StrictModel):
    approval_id: UUID
    proposal_id: UUID
    proposal_digest: str
    granted_by: str
    issued_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None



class ActionDecisionRead(StrictModel):
    proposal: ActionProposalRead
    approval: ApprovalRead | None


class GovernanceAuditRead(StrictModel):
    event_id: UUID
    event_type: str
    actor: str
    subject_id: str
    occurred_at: datetime
    correlation_id: UUID | None
    metadata: dict



class WorkspaceCreate(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    root_path: str = Field(min_length=1, max_length=1024)
    confirmed_by_user: Literal[True]


class WorkspaceRead(StrictModel):
    workspace_id: UUID
    name: str
    root_path: str
    status: Literal["active", "disabled"]
    created_by: str
    created_at: datetime
    disabled_at: datetime | None



class ExecutionConfirm(StrictModel):
    confirmed_by_user: Literal[True]
