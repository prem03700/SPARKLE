"""Local-private Knowledge Engine endpoints."""

from __future__ import annotations
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sparkle.db.session import get_db
from sparkle.knowledge.contracts import (
    ClaimCreate,
    ClaimRead,
    DocumentIngest,
    DocumentRead,
    SearchRead,
    SourceCreate,
    SourceRead,
    UserConfirm,
)
from sparkle.knowledge.service import KnowledgeError, knowledge_service

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def _translate(exc: KnowledgeError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.code)


def _source(row) -> SourceRead:
    return SourceRead.model_validate(row, from_attributes=True)


def _document(row, count: int, replayed: bool = False) -> DocumentRead:
    return DocumentRead(
        document_id=row.document_id,
        source_id=row.source_id,
        title=row.title,
        mime_type=row.mime_type,
        content_hash=row.content_hash,
        byte_size=row.byte_size,
        char_count=row.char_count,
        chunk_count=count,
        created_at=row.created_at,
        replayed=replayed,
    )


@router.post("/sources", response_model=SourceRead, status_code=status.HTTP_201_CREATED)
def create_source(payload: SourceCreate, db: Session = Depends(get_db)) -> SourceRead:
    try:
        return _source(knowledge_service.create_source(db, payload))
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.get("/sources", response_model=list[SourceRead])
def list_sources(db: Session = Depends(get_db)) -> list[SourceRead]:
    try:
        return [_source(row) for row in knowledge_service.list_sources(db)]
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.get("/sources/{source_id}", response_model=SourceRead)
def get_source(source_id: str, db: Session = Depends(get_db)) -> SourceRead:
    try:
        return _source(knowledge_service.get_source(db, source_id))
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.post(
    "/sources/{source_id}/documents",
    response_model=DocumentRead,
    status_code=status.HTTP_201_CREATED,
)
def ingest_document(
    source_id: str, payload: DocumentIngest, db: Session = Depends(get_db)
) -> DocumentRead:
    try:
        row, count, replayed = knowledge_service.ingest_text(db, source_id, payload)
        return _document(row, count, replayed)
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.get("/documents/{document_id}", response_model=DocumentRead)
def get_document(document_id: str, db: Session = Depends(get_db)) -> DocumentRead:
    try:
        row, count = knowledge_service.get_document(db, document_id)
        return _document(row, count)
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.get("/search", response_model=list[SearchRead])
def search_knowledge(
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    max_sensitivity: str = Query(
        default="restricted", pattern="^(normal|personal|sensitive|restricted)$"
    ),
    db: Session = Depends(get_db),
) -> list[SearchRead]:
    try:
        return [
            SearchRead(**row)
            for row in knowledge_service.search(db, q, limit=limit, max_sensitivity=max_sensitivity)
        ]
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.post("/claims", response_model=ClaimRead, status_code=status.HTTP_201_CREATED)
def create_claim(payload: ClaimCreate, db: Session = Depends(get_db)) -> ClaimRead:
    try:
        row = knowledge_service.create_claim(db, payload)
        return ClaimRead(**knowledge_service.get_claim(db, row.claim_id))
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.get("/claims", response_model=list[ClaimRead])
def list_claims(db: Session = Depends(get_db)) -> list[ClaimRead]:
    try:
        return [ClaimRead(**row) for row in knowledge_service.list_claims(db)]
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.get("/claims/{claim_id}", response_model=ClaimRead)
def get_claim(claim_id: str, db: Session = Depends(get_db)) -> ClaimRead:
    try:
        return ClaimRead(**knowledge_service.get_claim(db, claim_id))
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.post("/claims/{claim_id}/verify", response_model=ClaimRead)
def verify_claim(claim_id: str, payload: UserConfirm, db: Session = Depends(get_db)) -> ClaimRead:
    try:
        knowledge_service.verify_claim(db, claim_id)
        return ClaimRead(**knowledge_service.get_claim(db, claim_id))
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.post("/claims/{claim_id}/reject", response_model=ClaimRead)
def reject_claim(claim_id: str, payload: UserConfirm, db: Session = Depends(get_db)) -> ClaimRead:
    try:
        knowledge_service.reject_claim(db, claim_id)
        return ClaimRead(**knowledge_service.get_claim(db, claim_id))
    except KnowledgeError as exc:
        raise _translate(exc) from exc


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(source_id: str, payload: UserConfirm, db: Session = Depends(get_db)) -> None:
    try:
        knowledge_service.delete_source(db, source_id)
    except KnowledgeError as exc:
        raise _translate(exc) from exc
