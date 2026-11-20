"""Durable Governance policy service and ExecutionEngine GovernancePort implementation."""

from __future__ import annotations

import hmac
import fnmatch
import json
from pathlib import Path
from datetime import UTC, datetime, timedelta
from typing import Iterable
from uuid import UUID, uuid4

from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from sparkle.common.clock import now_iso, parse_iso
from sparkle.common.types import Actor, ActorKind
from sparkle.execution.contracts import (
    ActionProposal,
    RiskClass,
    ToolSpec,
)
from sparkle.execution.governance import PolicyDecision, _RISK_BY_EFFECT
from sparkle.execution.registry import ToolRegistry
from sparkle.orchestration.agents import AgentRegistry
from sparkle.execution.workspace import Workspace, DEFAULT_DENY
from sparkle.governance.contracts import (
    ActionProposalCreate,
    CapabilityGrantCreate,
    WorkspaceCreate,
)
from sparkle.governance.models import (
    ActionProposalRow,
    ApprovalGrantRow,
    ApprovedWorkspaceRow,
    CapabilityGrantRow,
    GovernanceAuditEvent,
)


class GovernanceError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        self.code = code
        self.message = message
        self.status_code = status_code


class GovernanceService:
    MAX_PROPOSAL_TTL = timedelta(hours=24)
    MAX_APPROVAL_TTL = timedelta(minutes=15)

    def __init__(
        self,
        session_factory: sessionmaker,
        registry: ToolRegistry,
        agent_registry: AgentRegistry | None = None,
    ):
        self.session_factory = session_factory
        self.registry = registry
        self.agent_registry = agent_registry or AgentRegistry()

    @staticmethod
    def _require_local_user(actor: Actor) -> None:
        if actor.kind is not ActorKind.USER or actor.id != "local":
            raise GovernanceError(
                "USER_APPROVAL_REQUIRED",
                "only the authenticated local user may decide governance",
                403,
            )

    @staticmethod
    def _event(
        db: Session,
        event_type: str,
        actor: str,
        subject_id: str,
        metadata: dict | None = None,
        correlation_id: str | None = None,
    ) -> None:
        db.add(
            GovernanceAuditEvent(
                event_id=str(uuid4()),
                event_type=event_type,
                actor=actor,
                subject_id=subject_id,
                occurred_at=now_iso(),
                correlation_id=correlation_id,
                metadata_json=json.dumps(metadata or {}, sort_keys=True, separators=(",", ":")),
            )
        )

    @staticmethod
    def _approval_required(spec: ToolSpec) -> bool:
        risk = _RISK_BY_EFFECT[spec.side_effect]
        return spec.requires_approval or risk is not RiskClass.LOW

    @staticmethod
    def _active_grant(db: Session, actor: Actor, capability: str, now: datetime) -> bool:
        rows = db.scalars(
            select(CapabilityGrantRow).where(
                CapabilityGrantRow.actor_kind == actor.kind.value,
                CapabilityGrantRow.actor_id == actor.id,
                CapabilityGrantRow.capability == capability,
                CapabilityGrantRow.revoked_at.is_(None),
            )
        ).all()
        return any(row.expires_at is None or parse_iso(row.expires_at) > now for row in rows)

    def grant_capability(
        self,
        db: Session,
        payload: CapabilityGrantCreate,
        *,
        granted_by: Actor,
        correlation_id: str | None = None,
    ) -> CapabilityGrantRow:
        self._require_local_user(granted_by)
        try:
            self.agent_registry.get(payload.actor_id)
        except ValueError as exc:
            raise GovernanceError(
                "UNKNOWN_AGENT", "capabilities can only be granted to registered agents", 422
            ) from exc
        known = {cap for spec in self.registry.specs() for cap in spec.required_capabilities}
        if payload.capability not in known:
            raise GovernanceError(
                "UNKNOWN_CAPABILITY", "capability is not declared by an enabled adapter", 422
            )
        if payload.expires_at is not None:
            expiry = payload.expires_at
            if expiry.tzinfo is None or expiry.utcoffset() is None or expiry <= datetime.now(UTC):
                raise GovernanceError(
                    "INVALID_EXPIRY", "grant expiry must be a future timezone-aware timestamp", 422
                )
        stamp = now_iso()
        row = CapabilityGrantRow(
            grant_id=str(uuid4()),
            actor_kind=payload.actor_kind.value,
            actor_id=payload.actor_id,
            capability=payload.capability,
            granted_by=granted_by.key,
            reason=payload.reason,
            created_at=stamp,
            expires_at=payload.expires_at.astimezone(UTC).isoformat()
            if payload.expires_at
            else None,
            revoked_at=None,
        )
        db.add(row)
        self._event(
            db,
            "capability.granted",
            granted_by.key,
            row.grant_id,
            {
                "actor_kind": row.actor_kind,
                "actor_id": row.actor_id,
                "capability": row.capability,
            },
            correlation_id,
        )
        db.commit()
        db.refresh(row)
        return row

    def list_capabilities(self, db: Session) -> list[CapabilityGrantRow]:
        return list(
            db.scalars(
                select(CapabilityGrantRow).order_by(desc(CapabilityGrantRow.created_at))
            ).all()
        )

    def revoke_capability(
        self,
        db: Session,
        grant_id: str,
        *,
        revoked_by: Actor,
        correlation_id: str | None = None,
    ) -> None:
        self._require_local_user(revoked_by)
        row = db.get(CapabilityGrantRow, grant_id)
        if row is None:
            raise GovernanceError("GRANT_NOT_FOUND", "capability grant not found", 404)
        if row.revoked_at is not None:
            return
        row.revoked_at = now_iso()
        self._event(
            db,
            "capability.revoked",
            revoked_by.key,
            row.grant_id,
            {
                "actor_kind": row.actor_kind,
                "actor_id": row.actor_id,
                "capability": row.capability,
            },
            correlation_id,
        )
        db.commit()

    def submit_proposal(
        self,
        db: Session,
        payload: ActionProposalCreate,
        *,
        actor: Actor,
        correlation_id: str | None = None,
        commit: bool = True,
    ) -> ActionProposalRow:
        try:
            tool = self.registry.get(payload.adapter)
        except Exception as exc:
            raise GovernanceError(
                "UNKNOWN_ADAPTER", "adapter is not registered or is disabled", 404
            ) from exc
        spec = tool.spec
        if actor.kind is ActorKind.USER and actor.id != "local":
            raise GovernanceError("UNKNOWN_USER", "proposal actor is not the local user", 403)
        if actor.kind is ActorKind.AGENT:
            try:
                manifest = self.agent_registry.get(actor.id)
            except ValueError as exc:
                raise GovernanceError(
                    "UNKNOWN_AGENT", "action actor is not registered", 403
                ) from exc
            if spec.tool_id not in manifest.allowed_tools:
                raise GovernanceError(
                    "TOOL_NOT_ALLOWED_FOR_AGENT", "adapter is not allowlisted for this agent", 403
                )
            now = datetime.now(UTC)
            missing = [
                capability
                for capability in spec.required_capabilities
                if not self._active_grant(db, actor, capability, now)
            ]
            if missing:
                raise GovernanceError(
                    "CAPABILITY_NOT_GRANTED", "agent lacks an active capability grant", 403
                )
        if spec.requires_workspace and not payload.workspace_id:
            raise GovernanceError(
                "WORKSPACE_REQUIRED", "this adapter requires an approved workspace", 422
            )
        if payload.adapter_version is not None and payload.adapter_version != spec.version:
            raise GovernanceError(
                "VERSION_MISMATCH", "adapter version does not match registered version", 409
            )
        try:
            self.registry.validate_input(tool, payload.parameters)
            proposal = ActionProposal(
                actor={"kind": actor.kind, "id": actor.id},
                action_type=payload.action_type,
                adapter=payload.adapter,
                adapter_version=spec.version,
                parameters=payload.parameters,
                risk_class=_RISK_BY_EFFECT[spec.side_effect],
                rationale_summary=payload.rationale_summary,
                expected_side_effects=payload.expected_side_effects,
                reversible=payload.reversible,
                idempotency_key=payload.idempotency_key,
                evidence_refs=payload.evidence_refs,
                workspace_id=payload.workspace_id,
            )
            digest = proposal.digest_for(spec.version)
        except Exception as exc:
            raise GovernanceError(
                "PROPOSAL_INVALID", "action proposal failed adapter validation", 422
            ) from exc
        existing = db.scalar(
            select(ActionProposalRow).where(
                ActionProposalRow.actor_kind == actor.kind.value,
                ActionProposalRow.actor_id == actor.id,
                ActionProposalRow.idempotency_key == proposal.idempotency_key,
            )
        )
        if existing is not None:
            if hmac.compare_digest(existing.proposal_digest, digest):
                return existing
            raise GovernanceError(
                "IDEMPOTENCY_CONFLICT",
                "proposal idempotency key was used for different action content",
                409,
            )
        stamp = datetime.now(UTC)
        expires = stamp + self.MAX_PROPOSAL_TTL
        row = ActionProposalRow(
            proposal_id=str(proposal.request_id),
            actor_kind=actor.kind.value,
            actor_id=actor.id,
            adapter=proposal.adapter,
            adapter_version=spec.version,
            action_type=proposal.action_type,
            proposal_digest=digest,
            idempotency_key=proposal.idempotency_key,
            risk_class=_RISK_BY_EFFECT[spec.side_effect].value,
            requires_approval=int(self._approval_required(spec)),
            status="pending_approval" if self._approval_required(spec) else "ready",
            payload_json=proposal.model_dump_json(),
            rationale_summary=proposal.rationale_summary,
            created_at=stamp.isoformat(),
            updated_at=stamp.isoformat(),
            expires_at=expires.isoformat(),
        )
        db.add(row)
        self._event(
            db,
            "action.proposed",
            actor.key,
            row.proposal_id,
            {
                "adapter": row.adapter,
                "digest": digest,
                "risk_class": row.risk_class,
                "requires_approval": bool(row.requires_approval),
            },
            correlation_id,
        )
        if commit:
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = db.scalar(
                    select(ActionProposalRow).where(
                        ActionProposalRow.actor_kind == actor.kind.value,
                        ActionProposalRow.actor_id == actor.id,
                        ActionProposalRow.idempotency_key == proposal.idempotency_key,
                    )
                )
                if existing is not None and hmac.compare_digest(existing.proposal_digest, digest):
                    return existing
                raise GovernanceError(
                    "IDEMPOTENCY_CONFLICT",
                    "proposal idempotency key was used for different action content",
                    409,
                )
            db.refresh(row)
        else:
            db.flush()
        return row

    def submit_agent_proposals(
        self,
        db: Session,
        payloads: list[ActionProposalCreate],
        *,
        agent_id: str,
        correlation_id: str | None = None,
    ) -> list[ActionProposalRow]:
        """Persist one agent's bounded proposal batch atomically under its trusted identity."""
        actor = Actor.agent(agent_id)
        try:
            rows = [
                self.submit_proposal(
                    db,
                    payload,
                    actor=actor,
                    correlation_id=correlation_id,
                    commit=False,
                )
                for payload in payloads
            ]
            db.commit()
            for row in rows:
                db.refresh(row)
            return rows
        except IntegrityError as exc:
            db.rollback()
            raise GovernanceError(
                "IDEMPOTENCY_CONFLICT",
                "agent proposal batch conflicted with an existing idempotency key",
                409,
            ) from exc
        except Exception:
            db.rollback()
            raise

    def list_proposals(
        self, db: Session, *, status_filter: str | None = None
    ) -> list[ActionProposalRow]:
        query = select(ActionProposalRow).order_by(desc(ActionProposalRow.created_at))
        if status_filter is not None:
            query = query.where(ActionProposalRow.status == status_filter)
        return list(db.scalars(query.limit(100)).all())

    def get_proposal(self, db: Session, proposal_id: str) -> ActionProposalRow:
        row = db.get(ActionProposalRow, proposal_id)
        if row is None:
            raise GovernanceError("PROPOSAL_NOT_FOUND", "action proposal not found", 404)
        now = datetime.now(UTC)
        if (
            row.status in ("pending_approval", "ready", "approved")
            and parse_iso(row.expires_at) <= now
        ):
            row.status = "expired"
            row.updated_at = now_iso()
            self._event(
                db,
                "action.expired",
                "system:governance",
                row.proposal_id,
                {"digest": row.proposal_digest},
            )
            db.commit()
        elif row.status == "approved":
            approval = self.approval_for(db, row.proposal_id)
            if (
                approval is None
                or approval.revoked_at is not None
                or parse_iso(approval.expires_at) <= now
            ):
                row.status = "pending_approval"
                row.updated_at = now_iso()
                self._event(
                    db,
                    "approval.expired",
                    "system:governance",
                    row.proposal_id,
                    {
                        "approval_id": approval.approval_id if approval else None,
                        "digest": row.proposal_digest,
                    },
                )
                db.commit()
        return row

    def decide_proposal(
        self,
        db: Session,
        proposal_id: str,
        *,
        decision: str,
        proposal_digest: str,
        user: Actor,
        reason: str = "",
        expires_in_seconds: int = 300,
        correlation_id: str | None = None,
    ) -> ApprovalGrantRow | None:
        self._require_local_user(user)
        row = self.get_proposal(db, proposal_id)
        if not hmac.compare_digest(row.proposal_digest, proposal_digest):
            raise GovernanceError(
                "DIGEST_MISMATCH", "proposal changed; review the current proposal", 409
            )
        if row.status not in ("pending_approval", "ready"):
            raise GovernanceError(
                "PROPOSAL_NOT_DECIDABLE", "proposal is no longer awaiting a decision", 409
            )
        if decision == "approve":
            try:
                current_spec = self.registry.get(row.adapter).spec
            except Exception as exc:
                raise GovernanceError(
                    "ADAPTER_UNAVAILABLE", "the registered adapter is no longer available", 409
                ) from exc
            if current_spec.version != row.adapter_version:
                raise GovernanceError(
                    "ADAPTER_VERSION_CHANGED", "adapter version changed; submit a new proposal", 409
                )
            if not self._approval_required(current_spec):
                raise GovernanceError(
                    "APPROVAL_NOT_REQUIRED", "this action does not require approval", 409
                )
            issued = datetime.now(UTC)
            expires = issued + timedelta(seconds=expires_in_seconds)
            approval = ApprovalGrantRow(
                approval_id=str(uuid4()),
                proposal_id=row.proposal_id,
                proposal_digest=row.proposal_digest,
                granted_by=user.key,
                issued_at=issued.isoformat(),
                expires_at=expires.isoformat(),
                revoked_at=None,
            )
            db.add(approval)
            row.status = "approved"
            row.updated_at = issued.isoformat()
            self._event(
                db,
                "action.approved",
                user.key,
                row.proposal_id,
                {
                    "approval_id": approval.approval_id,
                    "digest": row.proposal_digest,
                    "expires_at": approval.expires_at,
                },
                correlation_id,
            )
            db.commit()
            db.refresh(approval)
            return approval
        row.status = "rejected"
        row.updated_at = now_iso()
        self._event(
            db,
            "action.rejected",
            user.key,
            row.proposal_id,
            {
                "digest": row.proposal_digest,
                "reason_provided": bool(reason.strip()),
            },
            correlation_id,
        )
        db.commit()
        return None

    def revoke_approval(
        self,
        db: Session,
        approval_id: str,
        *,
        user: Actor,
        correlation_id: str | None = None,
    ) -> None:
        self._require_local_user(user)
        row = db.get(ApprovalGrantRow, approval_id)
        if row is None:
            raise GovernanceError("APPROVAL_NOT_FOUND", "approval not found", 404)
        if row.revoked_at is None:
            row.revoked_at = now_iso()
            proposal = db.get(ActionProposalRow, row.proposal_id)
            if proposal is not None and proposal.status == "approved":
                proposal.status = "pending_approval"
                proposal.updated_at = now_iso()
            self._event(
                db,
                "approval.revoked",
                user.key,
                row.proposal_id,
                {
                    "approval_id": approval_id,
                    "digest": row.proposal_digest,
                },
                correlation_id,
            )
            db.commit()

    # GovernancePort: called synchronously by ExecutionEngine immediately before execution.
    def decide(
        self, proposal: ActionProposal, spec: ToolSpec, digest: str, approval_id: UUID | None
    ) -> PolicyDecision:
        risk = _RISK_BY_EFFECT[spec.side_effect]
        if proposal.actor.kind not in spec.allowed_actor_kinds:
            return PolicyDecision(False, "ACTOR_KIND_NOT_ALLOWED", risk)
        if proposal.actor.kind is ActorKind.USER and proposal.actor.id != "local":
            return PolicyDecision(False, "UNKNOWN_USER", risk)
        with self.session_factory() as db:
            now = datetime.now(UTC)
            record = db.get(ActionProposalRow, str(proposal.request_id))
            if record is None:
                return PolicyDecision(False, "PROPOSAL_NOT_REGISTERED", risk)
            if (
                record.actor_kind != proposal.actor.kind.value
                or record.actor_id != proposal.actor.id
                or record.adapter != spec.tool_id
                or record.adapter_version != spec.version
                or not hmac.compare_digest(record.proposal_digest, digest)
            ):
                return PolicyDecision(False, "PROPOSAL_DIGEST_MISMATCH", risk)
            if parse_iso(record.expires_at) <= now:
                if record.status in ("pending_approval", "ready", "approved"):
                    record.status = "expired"
                    record.updated_at = now_iso()
                    self._event(
                        db,
                        "action.expired",
                        "system:governance",
                        record.proposal_id,
                        {"digest": digest},
                    )
                    db.commit()
                return PolicyDecision(False, "PROPOSAL_EXPIRED", risk)
            if record.status in ("rejected", "expired"):
                return PolicyDecision(False, "PROPOSAL_NOT_ACTIVE", risk)
            if proposal.actor.kind is not ActorKind.USER:
                if proposal.actor.kind is ActorKind.AGENT:
                    try:
                        manifest = self.agent_registry.get(proposal.actor.id)
                    except ValueError:
                        return PolicyDecision(False, "UNKNOWN_AGENT", risk)
                    if spec.tool_id not in manifest.allowed_tools:
                        return PolicyDecision(False, "TOOL_NOT_ALLOWED_FOR_AGENT", risk)
                for capability in spec.required_capabilities:
                    if not self._active_grant(db, proposal.actor.to_actor(), capability, now):
                        return PolicyDecision(False, "CAPABILITY_NOT_GRANTED", risk)
            if not (bool(record.requires_approval) or self._approval_required(spec)):
                if record.status != "ready":
                    return PolicyDecision(False, "PROPOSAL_NOT_READY", risk)
                return PolicyDecision(True, "ALLOWED", risk)
            if record.status != "approved":
                return PolicyDecision(False, "APPROVAL_REQUIRED", risk)
            if approval_id is None:
                return PolicyDecision(False, "APPROVAL_REQUIRED", risk)
            grant = db.get(ApprovalGrantRow, str(approval_id))
            if grant is None:
                return PolicyDecision(False, "APPROVAL_UNKNOWN", risk)
            if grant.revoked_at is not None:
                return PolicyDecision(False, "APPROVAL_REVOKED", risk)
            if grant.proposal_id != str(proposal.request_id) or not hmac.compare_digest(
                grant.proposal_digest, digest
            ):
                return PolicyDecision(False, "APPROVAL_DIGEST_MISMATCH", risk)
            if not (parse_iso(grant.issued_at) <= now < parse_iso(grant.expires_at)):
                record.status = "pending_approval"
                record.updated_at = now_iso()
                self._event(
                    db,
                    "approval.expired",
                    "system:governance",
                    record.proposal_id,
                    {
                        "approval_id": grant.approval_id,
                        "digest": digest,
                    },
                )
                db.commit()
                return PolicyDecision(False, "APPROVAL_EXPIRED", risk)
            if grant.granted_by != "user:local":
                return PolicyDecision(False, "APPROVER_NOT_USER", risk)
            return PolicyDecision(True, "ALLOWED_WITH_APPROVAL", risk, approval_id)

    def approval_for(self, db: Session, proposal_id: str) -> ApprovalGrantRow | None:
        return db.scalar(
            select(ApprovalGrantRow)
            .where(ApprovalGrantRow.proposal_id == proposal_id)
            .order_by(desc(ApprovalGrantRow.issued_at))
            .limit(1)
        )

    def expire_pending(self, db: Session) -> None:
        now = datetime.now(UTC)
        rows = db.scalars(
            select(ActionProposalRow).where(
                ActionProposalRow.status.in_(("pending_approval", "ready", "approved"))
            )
        ).all()
        changed = False
        for row in rows:
            if parse_iso(row.expires_at) <= now:
                row.status = "expired"
                row.updated_at = now_iso()
                self._event(
                    db,
                    "action.expired",
                    "system:governance",
                    row.proposal_id,
                    {"digest": row.proposal_digest},
                )
                changed = True
            elif row.status == "approved":
                approval = self.approval_for(db, row.proposal_id)
                if (
                    approval is None
                    or approval.revoked_at is not None
                    or parse_iso(approval.expires_at) <= now
                ):
                    row.status = "pending_approval"
                    row.updated_at = now_iso()
                    self._event(
                        db,
                        "approval.expired",
                        "system:governance",
                        row.proposal_id,
                        {
                            "approval_id": approval.approval_id if approval else None,
                            "digest": row.proposal_digest,
                        },
                    )
                    changed = True
        if changed:
            db.commit()

    @staticmethod
    def _approved_root(path_value: str) -> str:
        try:
            resolved = Path(path_value).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise GovernanceError(
                "WORKSPACE_PATH_INVALID",
                "workspace directory does not exist or cannot be resolved",
                422,
            ) from exc
        if not resolved.is_dir():
            raise GovernanceError(
                "WORKSPACE_PATH_INVALID", "workspace root must be an existing directory", 422
            )
        forbidden_exact = {
            Path("/"),
            Path("/home"),
            Path("/etc"),
            Path("/usr"),
            Path("/bin"),
            Path("/sbin"),
            Path("/lib"),
            Path("/lib64"),
            Path("/var"),
            Path("/proc"),
            Path("/sys"),
            Path("/dev"),
            Path("/boot"),
            Path("/root"),
            Path("/opt"),
            Path("/tmp"),
            Path("/run"),
            Path("/mnt"),
            Path("/media"),
            Path("/srv"),
        }
        system_roots = (
            Path("/etc"),
            Path("/usr"),
            Path("/bin"),
            Path("/sbin"),
            Path("/lib"),
            Path("/lib64"),
            Path("/var"),
            Path("/proc"),
            Path("/sys"),
            Path("/dev"),
            Path("/boot"),
            Path("/root"),
            Path("/opt"),
            Path("/run"),
        )
        home = Path.home().resolve()
        if (
            resolved in forbidden_exact
            or resolved == home
            or any(resolved == root or root in resolved.parents for root in system_roots)
        ):
            raise GovernanceError(
                "WORKSPACE_ROOT_FORBIDDEN", "workspace root is too broad or system-managed", 422
            )
        for part in resolved.parts:
            lowered = part.lower()
            if any(fnmatch.fnmatchcase(lowered, pattern.lower()) for pattern in DEFAULT_DENY):
                raise GovernanceError(
                    "WORKSPACE_ROOT_SENSITIVE",
                    "workspace root contains a protected path component",
                    422,
                )
        # Run the adapter's own root checks before storing the approval.
        try:
            Workspace(resolved, "workspace-validation")
        except Exception as exc:
            raise GovernanceError(
                "WORKSPACE_ROOT_FORBIDDEN",
                "workspace root is not accepted by filesystem policy",
                422,
            ) from exc
        return str(resolved)

    def register_workspace(
        self,
        db: Session,
        payload: WorkspaceCreate,
        *,
        user: Actor,
        correlation_id: str | None = None,
    ) -> ApprovedWorkspaceRow:
        self._require_local_user(user)
        root = self._approved_root(payload.root_path)
        existing = db.scalar(
            select(ApprovedWorkspaceRow).where(ApprovedWorkspaceRow.root_path == root)
        )
        if existing is not None:
            if existing.status == "active":
                raise GovernanceError(
                    "WORKSPACE_ALREADY_REGISTERED", "this directory is already registered", 409
                )
            existing.name = payload.name
            existing.status = "active"
            existing.disabled_at = None
            existing.created_by = user.key
            existing.created_at = now_iso()
            self._event(
                db,
                "workspace.reenabled",
                user.key,
                existing.workspace_id,
                {"name": existing.name},
                correlation_id,
            )
            db.commit()
            db.refresh(existing)
            return existing
        row = ApprovedWorkspaceRow(
            workspace_id=str(uuid4()),
            name=payload.name,
            root_path=root,
            status="active",
            created_by=user.key,
            created_at=now_iso(),
            disabled_at=None,
        )
        db.add(row)
        self._event(
            db, "workspace.approved", user.key, row.workspace_id, {"name": row.name}, correlation_id
        )
        db.commit()
        db.refresh(row)
        return row

    def get_workspace(self, db: Session, workspace_id: str) -> ApprovedWorkspaceRow:
        row = db.get(ApprovedWorkspaceRow, workspace_id)
        if row is None:
            raise GovernanceError("WORKSPACE_NOT_FOUND", "approved workspace not found", 404)
        return row

    def list_workspaces(self, db: Session) -> list[ApprovedWorkspaceRow]:
        return list(
            db.scalars(
                select(ApprovedWorkspaceRow).order_by(desc(ApprovedWorkspaceRow.created_at))
            ).all()
        )

    def disable_workspace(
        self,
        db: Session,
        workspace_id: str,
        *,
        user: Actor,
        correlation_id: str | None = None,
    ) -> None:
        self._require_local_user(user)
        row = db.get(ApprovedWorkspaceRow, workspace_id)
        if row is None:
            raise GovernanceError("WORKSPACE_NOT_FOUND", "approved workspace not found", 404)
        if row.status == "disabled":
            return
        row.status = "disabled"
        row.disabled_at = now_iso()
        self._event(
            db, "workspace.disabled", user.key, row.workspace_id, {"name": row.name}, correlation_id
        )
        db.commit()

    def record_execution_result(
        self,
        db: Session,
        proposal_id: str,
        *,
        execution_id: str,
        proposal_digest: str,
        state: str,
        status: str,
        attempt: int,
        error_code: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        row = self.get_proposal(db, proposal_id)
        if not hmac.compare_digest(row.proposal_digest, proposal_digest):
            raise GovernanceError(
                "EXECUTION_DIGEST_MISMATCH",
                "execution journal does not match the current proposal",
                409,
            )
        if row.status == "executed" and state == "SUCCEEDED":
            return
        self._event(
            db,
            "action.execution_result",
            "user:local",
            proposal_id,
            {
                "execution_id": execution_id,
                "state": state,
                "status": status,
                "attempt": attempt,
                "error_code": error_code,
            },
            correlation_id,
        )
        if state == "SUCCEEDED":
            row.status = "executed"
            row.updated_at = now_iso()
        db.commit()

    def list_audit(self, db: Session, *, limit: int = 100) -> list[GovernanceAuditEvent]:
        return list(
            db.scalars(
                select(GovernanceAuditEvent)
                .order_by(desc(GovernanceAuditEvent.occurred_at))
                .limit(limit)
            ).all()
        )


def active_capability_rows(rows: Iterable[CapabilityGrantRow]) -> list[CapabilityGrantRow]:
    now = datetime.now(UTC)
    return [
        row
        for row in rows
        if row.revoked_at is None and (row.expires_at is None or parse_iso(row.expires_at) > now)
    ]
