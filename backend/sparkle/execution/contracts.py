"""Versioned, strict contracts for the Execution Engine.

Aligned with docs/architecture/INTEGRATION_CONTRACTS.md (common envelope, ActionProposal,
result statuses) and ADR-0004 (proposal -> policy -> digest-bound approval -> scoped adapter).
These types are additive to the shared contracts; they do not change them.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sparkle.common.types import Actor, ActorKind

CONTRACT_VERSION = "1.0.0"

TOOL_ID_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
CAPABILITY_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")
ACTOR_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SideEffect(StrEnum):
    NONE = "none"  # pure computation, no persistent effect on the host
    READ = "read"  # reads host state
    WRITE = "write"  # creates/modifies state inside an approved scope; recoverable
    DESTRUCTIVE = "destructive"  # removes or irreversibly changes state
    EXTERNAL = "external"  # leaves the sandbox: host applications, devices, network


class Idempotency(StrEnum):
    IDEMPOTENT = "idempotent"  # repeating yields the same state/result
    CONDITIONAL = "conditional"  # safe to repeat only because a precondition rejects the 2nd run
    NON_IDEMPOTENT = "non_idempotent"  # repeating may duplicate effects: never auto-resubmitted


class NetworkPolicy(StrEnum):
    NONE = "none"  # no network at all (the only policy supported in this release)


class WorkspaceAccess(StrEnum):
    NONE = "none"
    READ = "read"
    WRITE = "write"


class ExecutionState(StrEnum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"
    INTERRUPTED = "INTERRUPTED"  # engine died mid-run; found by recover()


TERMINAL_STATES = frozenset(
    {
        ExecutionState.SUCCEEDED,
        ExecutionState.FAILED,
        ExecutionState.REJECTED,
        ExecutionState.CANCELLED,
        ExecutionState.TIMED_OUT,
    }
)


class ResultStatus(StrEnum):
    """Exactly the four statuses of the shared result envelope."""

    SUCCESS = "success"
    REJECTED = "rejected"
    RETRYABLE_FAILURE = "retryable_failure"
    PERMANENT_FAILURE = "permanent_failure"


class RiskClass(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ResourceLimits(StrictModel):
    max_memory_mb: int = Field(default=512, ge=16, le=8192)
    max_cpu_seconds: int = Field(default=30, ge=1, le=600)
    max_output_bytes: int = Field(default=1_048_576, ge=1024, le=16_777_216)
    max_file_bytes: int = Field(default=5_242_880, ge=1024, le=268_435_456)
    max_processes: int = Field(default=16, ge=1, le=256)
    max_open_files: int = Field(default=64, ge=8, le=1024)
    scratch_mb: int = Field(default=64, ge=1, le=2048)


def _contains_key(node: Any, key: str) -> bool:
    if isinstance(node, dict):
        return key in node or any(_contains_key(v, key) for v in node.values())
    if isinstance(node, list):
        return any(_contains_key(v, key) for v in node)
    return False


def check_schema_safe(schema: dict[str, Any]) -> None:
    """Validate a JSON Schema and refuse `$ref` (no reference resolution, no remote fetches)."""
    Draft202012Validator.check_schema(schema)
    if _contains_key(schema, "$ref") or _contains_key(schema, "$dynamicRef"):
        raise ValueError("schemas may not use $ref")


class ToolSpec(StrictModel):
    """Everything the engine needs to know about a tool *before* it may run.

    The twelve fields required by the Execution Engine brief map to: tool_id, version,
    description, input_schema, output_schema, required_capabilities, (requires_approval,
    allowed_actor_kinds), limits, timeout_seconds, network, side_effect, idempotency.
    """

    tool_id: str
    version: str
    description: str = Field(min_length=10, max_length=1000)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    required_capabilities: list[str] = Field(min_length=1, max_length=8)
    requires_approval: bool
    allowed_actor_kinds: list[ActorKind] = Field(
        default_factory=lambda: [ActorKind.USER, ActorKind.AGENT, ActorKind.SYSTEM], min_length=1
    )
    limits: ResourceLimits = Field(default_factory=ResourceLimits)
    timeout_seconds: float = Field(gt=0, le=1800)
    network: NetworkPolicy = NetworkPolicy.NONE
    side_effect: SideEffect
    idempotency: Idempotency
    workspace_access: WorkspaceAccess = WorkspaceAccess.NONE
    requires_workspace: bool = False

    @field_validator("tool_id")
    @classmethod
    def _tool_id(cls, value: str) -> str:
        if not TOOL_ID_RE.match(value):
            raise ValueError("tool_id must look like 'category.name'")
        return value

    @field_validator("version")
    @classmethod
    def _version(cls, value: str) -> str:
        if not SEMVER_RE.match(value):
            raise ValueError("version must be semver MAJOR.MINOR.PATCH")
        return value

    @field_validator("required_capabilities")
    @classmethod
    def _caps(cls, value: list[str]) -> list[str]:
        for cap in value:
            if not CAPABILITY_RE.match(cap):
                raise ValueError("capability names look like 'fs.write'")
        return value

    @field_validator("input_schema", "output_schema")
    @classmethod
    def _schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        check_schema_safe(value)
        if value.get("type") != "object":
            raise ValueError("top-level schema must have type=object")
        return value

    @field_validator("input_schema")
    @classmethod
    def _closed_input(cls, value: dict[str, Any]) -> dict[str, Any]:
        if value.get("additionalProperties") is not False:
            raise ValueError("input_schema must set additionalProperties=false")
        return value

    @model_validator(mode="after")
    def _consistency(self) -> ToolSpec:
        if self.network is not NetworkPolicy.NONE:
            raise ValueError("network access is not supported in this release")
        if (
            self.side_effect in (SideEffect.DESTRUCTIVE, SideEffect.EXTERNAL)
            and not self.requires_approval
        ):
                raise ValueError("destructive/external tools must require approval")
        if self.requires_workspace and self.workspace_access is WorkspaceAccess.NONE:
            raise ValueError("requires_workspace needs workspace_access")
        if (
            self.side_effect is SideEffect.WRITE
            and self.requires_workspace
            and self.workspace_access is not WorkspaceAccess.WRITE
        ):
                raise ValueError("workspace write tools need write workspace access")
        return self


class ActorRef(StrictModel):
    kind: ActorKind
    id: str

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not ACTOR_ID_RE.match(value):
            raise ValueError("invalid actor id")
        return value

    @classmethod
    def of(cls, actor: Actor) -> ActorRef:
        return cls(kind=actor.kind, id=actor.id)

    def to_actor(self) -> Actor:
        return Actor(self.kind, self.id)

    @property
    def key(self) -> str:
        return f"{self.kind.value}:{self.id}"


def canonical_json(value: Any) -> bytes:
    """Deterministic JSON used for digests. NaN/Infinity are rejected."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


class ActionProposal(StrictModel):
    """An agent's *request* to act. Never an executable command (INTEGRATION_CONTRACTS §3)."""

    contract_version: str = CONTRACT_VERSION
    request_id: UUID = Field(default_factory=uuid4)
    correlation_id: UUID = Field(default_factory=uuid4)
    requested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    actor: ActorRef
    action_type: str = Field(min_length=3, max_length=64)
    adapter: str  # tool_id
    adapter_version: str | None = None  # optional pin
    parameters: dict[str, Any] = Field(default_factory=dict)
    risk_class: RiskClass = RiskClass.LOW  # advisory only; policy recomputes from the ToolSpec
    rationale_summary: str = Field(default="", max_length=1000)
    expected_side_effects: list[str] = Field(default_factory=list, max_length=20)
    reversible: bool = True
    idempotency_key: str = Field(min_length=8, max_length=128)
    evidence_refs: list[str] = Field(default_factory=list, max_length=50)
    workspace_id: str | None = Field(default=None, max_length=64)

    @field_validator("contract_version")
    @classmethod
    def _major(cls, value: str) -> str:
        if value.split(".")[0] != CONTRACT_VERSION.split(".")[0]:
            raise ValueError("unsupported contract major version")
        return value

    def digest_for(self, tool_version: str) -> str:
        """SHA-256 over the immutable *content* of the action.

        Approval binds to this value. Any change to tool/version, action type, parameters,
        actor, idempotency key, workspace, declared side effects, reversibility or evidence
        references yields a different digest and therefore needs new approval. Envelope fields
        (request_id, timestamps, rationale and advisory risk label) are excluded on purpose.
        """
        body = {
            "adapter": self.adapter,
            "tool_version": tool_version,
            "action_type": self.action_type,
            "parameters": self.parameters,
            "actor": self.actor.key,
            "idempotency_key": self.idempotency_key,
            "workspace_id": self.workspace_id,
            "expected_side_effects": self.expected_side_effects,
            "reversible": self.reversible,
            "evidence_refs": self.evidence_refs,
        }
        return hashlib.sha256(canonical_json(body)).hexdigest()


class ApprovalGrant(StrictModel):
    """A human decision, bound to one proposal digest, with an expiry."""

    approval_id: UUID = Field(default_factory=uuid4)
    proposal_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    granted_by: ActorRef
    issued_at: datetime
    expires_at: datetime


class ErrorInfo(StrictModel):
    code: str
    message: str = Field(max_length=500)
    retryable: bool = False


class ExecutionResult(StrictModel):
    contract_version: str = CONTRACT_VERSION
    request_id: UUID
    execution_id: UUID
    status: ResultStatus
    state: ExecutionState
    data: dict[str, Any] | None = None
    error: ErrorInfo | None = None
    proposal_digest: str | None = None
    duration_ms: int = 0
    replayed: bool = False
    attempt: int = 1
