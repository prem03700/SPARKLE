"""Persisted conversations and consent-gated local model turns."""

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from sparkle.api.v1.intelligence import get_gateway
from sparkle.conversations.contracts import (
    ConversationCreate,
    ConversationDetail,
    ConversationRead,
    ConversationTurn,
    MessageCreate,
    MessageRead,
)
from sparkle.conversations.models import ConversationMessage
from sparkle.conversations.service import (
    ConversationConsentRequired,
    ConversationInferenceFailed,
    ConversationIdempotencyConflict,
    ConversationNotFound,
    ConversationTurnInProgress,
    ConversationService,
    conversation_service,
)
from sparkle.db.session import get_db
from sparkle.intelligence.gateway import IntelligenceGateway

router = APIRouter(prefix="/conversations", tags=["conversations"])


def get_conversation_service() -> ConversationService:
    return conversation_service


def _message(row: ConversationMessage) -> MessageRead:
    return MessageRead(
        message_id=row.message_id,
        role=row.role,
        content=row.content,
        status=row.status,
        model_id=row.model_id,
        error_code=row.error_code,
        created_at=row.created_at,
        output_trust="untrusted" if row.role == "assistant" else None,
    )


def _not_found(exc: ConversationNotFound) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


@router.get("", response_model=list[ConversationRead])
def list_conversations(
    db: Session = Depends(get_db),
    service: ConversationService = Depends(get_conversation_service),
) -> list[ConversationRead]:
    return [
        ConversationRead(
            conversation_id=row.conversation_id,
            title=row.title,
            created_at=row.created_at,
            updated_at=row.updated_at,
            message_count=count,
        )
        for row, count in service.list(db)
    ]


@router.post("", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreate,
    db: Session = Depends(get_db),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationRead:
    try:
        row = service.create(db, payload)
    except ConversationConsentRequired as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ConversationRead(
        conversation_id=row.conversation_id,
        title=row.title,
        created_at=row.created_at,
        updated_at=row.updated_at,
        message_count=0,
    )


@router.get("/{conversation_id}", response_model=ConversationDetail)
def get_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationDetail:
    try:
        row, messages = service.detail(db, conversation_id)
    except ConversationNotFound as exc:
        raise _not_found(exc) from exc
    return ConversationDetail(
        conversation_id=row.conversation_id,
        title=row.title,
        created_at=row.created_at,
        updated_at=row.updated_at,
        messages=[_message(message) for message in messages],
    )


@router.post("/{conversation_id}/messages", response_model=ConversationTurn)
async def send_message(
    conversation_id: str,
    payload: MessageCreate,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
    db: Session = Depends(get_db),
    gateway: IntelligenceGateway = Depends(get_gateway),
    service: ConversationService = Depends(get_conversation_service),
) -> ConversationTurn:
    try:
        user_message, assistant_message, replayed = await service.send(
            db, gateway, conversation_id, payload, idempotency_key
        )
    except ConversationNotFound as exc:
        raise _not_found(exc) from exc
    except ConversationConsentRequired as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ConversationInferenceFailed as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": exc.code, "retryable": exc.retryable},
        ) from exc
    except ConversationTurnInProgress as exc:
        raise HTTPException(status_code=409, detail=str(exc), headers={"Retry-After": "2"}) from exc
    except ConversationIdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ConversationTurn(
        user_message=_message(user_message),
        assistant_message=_message(assistant_message),
        replayed=replayed,
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: str,
    db: Session = Depends(get_db),
    service: ConversationService = Depends(get_conversation_service),
) -> None:
    try:
        service.delete(db, conversation_id)
    except ConversationNotFound as exc:
        raise _not_found(exc) from exc
