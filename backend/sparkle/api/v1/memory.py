"""User-reviewed memory proposals, retrieval and privacy controls."""

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from sparkle.db.session import get_db
from sparkle.memory.contracts import MemoryDetail, MemoryProposalCreate, MemoryRead, MemorySearchResult
from sparkle.memory.service import memory_service
from sparkle.memory.grants import AgentGrantCreate, AgentGrantRead, agent_memory_grants
from sparkle.memory.types import MemoryStatus

router = APIRouter(prefix="/memory", tags=["memory"])


@router.post("/proposals", response_model=MemoryRead, status_code=status.HTTP_201_CREATED)
def propose_memory(
    payload: MemoryProposalCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> MemoryRead:
    return memory_service.propose(
        db, payload, correlation_id=getattr(request.state, "request_id", None)
    )


@router.get("/proposals", response_model=list[MemoryRead])
def list_memory_proposals(db: Session = Depends(get_db)) -> list[MemoryRead]:
    return memory_service.list_memories(db, status=MemoryStatus.PROPOSED)


@router.get("", response_model=list[MemoryRead])
def list_memories(
    status_filter: MemoryStatus = Query(default=MemoryStatus.ACTIVE, alias="status"),
    db: Session = Depends(get_db),
) -> list[MemoryRead]:
    return memory_service.list_memories(db, status=status_filter)


@router.get("/search", response_model=list[MemorySearchResult])
def search_memories(
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> list[MemorySearchResult]:
    return [MemorySearchResult(**item) for item in memory_service.search(db, q, limit=limit)]




@router.post("/agent-grants", response_model=AgentGrantRead, status_code=status.HTTP_201_CREATED)
def create_agent_memory_grant(
    payload: AgentGrantCreate,
    db: Session = Depends(get_db),
) -> AgentGrantRead:
    return agent_memory_grants.create(db, payload)


@router.get("/agent-grants", response_model=list[AgentGrantRead])
def list_agent_memory_grants(db: Session = Depends(get_db)) -> list[AgentGrantRead]:
    return agent_memory_grants.list(db)


@router.delete("/agent-grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_agent_memory_grant(grant_id: str, db: Session = Depends(get_db)) -> None:
    agent_memory_grants.revoke(db, grant_id)


@router.get("/{memory_id}", response_model=MemoryDetail)
def get_memory(memory_id: str, db: Session = Depends(get_db)) -> MemoryDetail:
    return memory_service.detail(db, memory_id)


@router.post("/{memory_id}/approve", response_model=MemoryRead)
def approve_memory(
    memory_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> MemoryRead:
    return memory_service.approve(
        db, memory_id, correlation_id=getattr(request.state, "request_id", None)
    )


@router.post("/{memory_id}/reject", status_code=status.HTTP_204_NO_CONTENT)
def reject_memory(
    memory_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> None:
    memory_service.reject(
        db, memory_id, correlation_id=getattr(request.state, "request_id", None)
    )


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(
    memory_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> None:
    memory_service.delete(
        db, memory_id, correlation_id=getattr(request.state, "request_id", None)
    )
