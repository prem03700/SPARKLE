"""User-facing action proposal, capability and approval controls."""
from __future__ import annotations

import json
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from sparkle.common.types import Actor
from sparkle.execution.governance import _RISK_BY_EFFECT
from sparkle.orchestration.agents import AgentRegistry
from sparkle.db.session import get_db
from sparkle.governance.bootstrap import get_governance_service
from sparkle.governance.contracts import (
    ActionDecisionRead,
    ActionProposalCreate,
    ActionProposalRead,
    ApprovalDecision,
    ApprovalRead,
    CapabilityGrantCreate,
    CapabilityGrantRead,
    GovernanceAuditRead,
    WorkspaceCreate,
    WorkspaceRead,
)
from sparkle.governance.models import ActionProposalRow, ApprovalGrantRow
from sparkle.governance.service import GovernanceError, GovernanceService, active_capability_rows

router = APIRouter(prefix="/governance", tags=["governance"])


def _proposal_read(row: ActionProposalRow, approval: ApprovalGrantRow | None = None) -> ActionProposalRead:
    payload = json.loads(row.payload_json)
    return ActionProposalRead(
        proposal_id=UUID(row.proposal_id),
        actor_kind=row.actor_kind,
        actor_id=row.actor_id,
        action_type=row.action_type,
        adapter=row.adapter,
        adapter_version=row.adapter_version,
        proposal_digest=row.proposal_digest,
        risk_class=row.risk_class,
        requires_approval=bool(row.requires_approval),
        status=row.status,
        parameters=payload["parameters"],
        rationale_summary=row.rationale_summary,
        expected_side_effects=payload["expected_side_effects"],
        reversible=payload["reversible"],
        idempotency_key=payload["idempotency_key"],
        workspace_id=payload["workspace_id"],
        created_at=datetime.fromisoformat(row.created_at),
        updated_at=datetime.fromisoformat(row.updated_at),
        expires_at=datetime.fromisoformat(row.expires_at),
        approval_id=UUID(approval.approval_id) if approval else None,
        approval_expires_at=datetime.fromisoformat(approval.expires_at) if approval else None,
    )


@router.get("/catalog")
def get_governance_catalog(
    service: GovernanceService = Depends(get_governance_service),
) -> dict:
    return {
        "agents": [
            {"id": agent["id"], "name": agent["name"], "description": agent["description"]}
            for agent in AgentRegistry().list()
        ],
        "adapters": [
            {
                "tool_id": spec.tool_id,
                "version": spec.version,
                "description": spec.description,
                "required_capabilities": spec.required_capabilities,
                "side_effect": spec.side_effect.value,
                "risk_class": _RISK_BY_EFFECT[spec.side_effect].value,
                "requires_approval": service._approval_required(spec),
                "requires_workspace": spec.requires_workspace,
                "input_schema": spec.input_schema,
            }
            for spec in service.registry.specs()
        ],
    }


@router.post("/proposals", response_model=ActionProposalRead, status_code=status.HTTP_201_CREATED)
def create_action_proposal(
    payload: ActionProposalCreate,
    request: Request,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> ActionProposalRead:
    try:
        row = service.submit_proposal(
            db, payload, actor=Actor.user("local"),
            correlation_id=getattr(request.state, "request_id", None),
        )
        return _proposal_read(row)
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/proposals", response_model=list[ActionProposalRead])
def list_action_proposals(
    status_filter: str | None = Query(default=None, alias="status", pattern=r"^(pending_approval|ready|approved|rejected|expired|executed)$"),
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> list[ActionProposalRead]:
    service.expire_pending(db)
    return [_proposal_read(row, service.approval_for(db, row.proposal_id)) for row in service.list_proposals(db, status_filter=status_filter)]


@router.get("/proposals/{proposal_id}", response_model=ActionProposalRead)
def get_action_proposal(
    proposal_id: UUID,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> ActionProposalRead:
    try:
        row = service.get_proposal(db, str(proposal_id))
        return _proposal_read(row, service.approval_for(db, row.proposal_id))
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.post("/proposals/{proposal_id}/decision", response_model=ActionDecisionRead)
def decide_action_proposal(
    proposal_id: UUID,
    payload: ApprovalDecision,
    request: Request,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> ActionDecisionRead:
    try:
        approval = service.decide_proposal(
            db, str(proposal_id), decision=payload.decision,
            proposal_digest=payload.proposal_digest, user=Actor.user("local"),
            reason=payload.reason, expires_in_seconds=payload.expires_in_seconds,
            correlation_id=getattr(request.state, "request_id", None),
        )
        row = service.get_proposal(db, str(proposal_id))
        return ActionDecisionRead(
            proposal=_proposal_read(row, approval),
            approval=ApprovalRead.model_validate({
                "approval_id": approval.approval_id,
                "proposal_id": approval.proposal_id,
                "proposal_digest": approval.proposal_digest,
                "granted_by": approval.granted_by,
                "issued_at": approval.issued_at,
                "expires_at": approval.expires_at,
                "revoked_at": approval.revoked_at,
            }) if approval else None,
        )
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.delete("/approvals/{approval_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_approval(
    approval_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> None:
    try:
        service.revoke_approval(
            db, str(approval_id), user=Actor.user("local"),
            correlation_id=getattr(request.state, "request_id", None),
        )
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.post("/capability-grants", response_model=CapabilityGrantRead, status_code=status.HTTP_201_CREATED)
def create_capability_grant(
    payload: CapabilityGrantCreate,
    request: Request,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> CapabilityGrantRead:
    try:
        row = service.grant_capability(
            db, payload, granted_by=Actor.user("local"),
            correlation_id=getattr(request.state, "request_id", None),
        )
        return CapabilityGrantRead.model_validate({
            **{key: getattr(row, key) for key in (
                "grant_id", "actor_kind", "actor_id", "capability", "granted_by",
                "reason", "created_at", "expires_at", "revoked_at",
            )},
            "active": True,
        })
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/capability-grants", response_model=list[CapabilityGrantRead])
def list_capability_grants(
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> list[CapabilityGrantRead]:
    active_ids = {row.grant_id for row in active_capability_rows(service.list_capabilities(db))}
    return [
        CapabilityGrantRead.model_validate({
            **{key: getattr(row, key) for key in (
                "grant_id", "actor_kind", "actor_id", "capability", "granted_by",
                "reason", "created_at", "expires_at", "revoked_at",
            )},
            "active": row.grant_id in active_ids,
        })
        for row in service.list_capabilities(db)
    ]


@router.delete("/capability-grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_capability_grant(
    grant_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> None:
    try:
        service.revoke_capability(
            db, str(grant_id), revoked_by=Actor.user("local"),
            correlation_id=getattr(request.state, "request_id", None),
        )
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.post("/workspaces", response_model=WorkspaceRead, status_code=status.HTTP_201_CREATED)
def register_workspace(
    payload: WorkspaceCreate,
    request: Request,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> WorkspaceRead:
    try:
        row = service.register_workspace(
            db, payload, user=Actor.user("local"),
            correlation_id=getattr(request.state, "request_id", None),
        )
        return WorkspaceRead.model_validate(row, from_attributes=True)
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/workspaces", response_model=list[WorkspaceRead])
def list_approved_workspaces(
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> list[WorkspaceRead]:
    return [WorkspaceRead.model_validate(row, from_attributes=True) for row in service.list_workspaces(db)]


@router.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def disable_approved_workspace(
    workspace_id: UUID,
    request: Request,
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> None:
    try:
        service.disable_workspace(
            db, str(workspace_id), user=Actor.user("local"),
            correlation_id=getattr(request.state, "request_id", None),
        )
    except GovernanceError as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/audit", response_model=list[GovernanceAuditRead])
def list_governance_audit(
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    service: GovernanceService = Depends(get_governance_service),
) -> list[GovernanceAuditRead]:
    return [
        GovernanceAuditRead(
            event_id=UUID(row.event_id), event_type=row.event_type, actor=row.actor,
            subject_id=row.subject_id, occurred_at=datetime.fromisoformat(row.occurred_at),
            correlation_id=UUID(row.correlation_id) if row.correlation_id else None,
            metadata=json.loads(row.metadata_json),
        )
        for row in service.list_audit(db, limit=limit)
    ]
