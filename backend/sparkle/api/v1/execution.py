"""Explicit user-confirmed execution of durable, governed action proposals."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from sparkle.db.session import get_db
from sparkle.execution.bootstrap import get_execution_engine
from sparkle.execution.contracts import ActionProposal, ExecutionResult
from sparkle.execution.engine import ExecutionEngine
from sparkle.execution.workspace import Workspace
from sparkle.governance.contracts import ExecutionConfirm
from sparkle.governance.service import GovernanceError, GovernanceService
from sparkle.governance.bootstrap import get_governance_service

router = APIRouter(prefix="/execution", tags=["execution"])


@router.post("/proposals/{proposal_id}/execute", response_model=ExecutionResult)
async def execute_approved_proposal(
    proposal_id: UUID,
    payload: ExecutionConfirm,
    request: Request,
    db: Session = Depends(get_db),
    governance: GovernanceService = Depends(get_governance_service),
    engine: ExecutionEngine = Depends(get_execution_engine),
) -> ExecutionResult:
    # Recover a successful journal commit before checking approval expiry. The action may
    # already have happened even if the process stopped before the Governance status update.
    journal_row = engine.journal.get(str(proposal_id))
    if journal_row and journal_row.get("state") == "SUCCEEDED" and journal_row.get("result_json"):
        try:
            row = governance.get_proposal(db, str(proposal_id))
            if (
                journal_row.get("proposal_digest") != row.proposal_digest
                or journal_row.get("actor_key") != f"{row.actor_kind}:{row.actor_id}"
            ):
                raise GovernanceError("EXECUTION_DIGEST_MISMATCH", "execution journal does not match the current proposal", 409)
            recovered = ExecutionResult.model_validate_json(journal_row["result_json"])
            governance.record_execution_result(
                db,
                row.proposal_id,
                execution_id=str(recovered.execution_id),
                proposal_digest=row.proposal_digest,
                state=recovered.state.value,
                status=recovered.status.value,
                attempt=recovered.attempt,
                error_code=recovered.error.code if recovered.error else None,
                correlation_id=getattr(request.state, "request_id", None),
            )
            return recovered.model_copy(update={"replayed": True})
        except GovernanceError as exc:
            raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail={"code": "EXECUTION_RESULT_INVALID", "message": "stored execution result is invalid; action will not be repeated"}) from exc

    try:
        row = governance.get_proposal(db, str(proposal_id))
    except GovernanceError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc

    # A completed proposal without a successful journal result is never re-executed.
    if row.status == "executed":
        raise HTTPException(status_code=409, detail={"code": "EXECUTION_RESULT_UNAVAILABLE", "message": "completed execution result is unavailable; action will not be repeated"})

    if row.status not in ("ready", "approved"):
        raise HTTPException(status_code=409, detail={"code": "PROPOSAL_NOT_EXECUTABLE", "message": "proposal must be ready or approved before execution"})
    if row.requires_approval and row.status != "approved":
        raise HTTPException(status_code=409, detail={"code": "APPROVAL_REQUIRED", "message": "user approval is required before execution"})

    approval = governance.approval_for(db, row.proposal_id)
    approval_id = None
    if row.requires_approval:
        if approval is None or approval.revoked_at is not None or datetime.fromisoformat(approval.expires_at) <= datetime.now(UTC):
            raise HTTPException(status_code=409, detail={"code": "APPROVAL_EXPIRED", "message": "a current user approval is required"})
        approval_id = UUID(approval.approval_id)

    # Refresh the runtime workspace map from user-approved, currently active roots.
    workspaces: dict[str, Workspace] = {}
    for item in governance.list_workspaces(db):
        if item.status != "active":
            continue
        try:
            resolved_root = Path(item.root_path).resolve(strict=True)
            if str(resolved_root) != item.root_path:
                continue
            workspaces[item.workspace_id] = Workspace(resolved_root, item.workspace_id)
        except Exception:
            # Missing/moved/invalid roots fail closed. They are never silently re-resolved elsewhere.
            continue
    engine.workspaces = workspaces

    proposal = ActionProposal.model_validate_json(row.payload_json)
    result = await engine.execute(proposal, approval_id=approval_id)
    governance.record_execution_result(
        db,
        row.proposal_id,
        execution_id=str(result.execution_id),
        proposal_digest=row.proposal_digest,
        state=result.state.value,
        status=result.status.value,
        attempt=result.attempt,
        error_code=result.error.code if result.error else None,
        correlation_id=getattr(request.state, "request_id", None),
    )
    return result
