"""User-controlled memory lifecycle with provenance, audit and transactional outbox."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from sparkle.common.clock import now_iso, parse_iso
from sparkle.identity.contracts import ConsentPurpose
from sparkle.identity.service import IdentityNotFound, identity_service
from sparkle.memory.contracts import MemoryProposalCreate
from sparkle.memory.errors import MemoryForbidden, MemoryNotFound, MemoryStateError, MemoryValidationError
from sparkle.memory.models import (
    MemoryAudit,
    MemoryEmbedding,
    MemoryOutbox,
    MemoryProvenance,
    MemoryRow,
    MemoryVersion,
)
from sparkle.memory.types import MemoryStatus

LOCAL_USER_ID = "local"
MEMORY_CONSENT_SCOPE = "local"


class MemoryService:
    def _require_profile(self, db: Session) -> None:
        try:
            identity_service.get_profile(db)
        except IdentityNotFound as exc:
            raise MemoryForbidden("profile_required") from exc

    def _require_consent(self, db: Session) -> None:
        self._require_profile(db)
        try:
            status = identity_service.consent_status(
                db, ConsentPurpose.MEMORY_PERSISTENCE, MEMORY_CONSENT_SCOPE
            )
        except IdentityNotFound as exc:
            raise MemoryForbidden("profile_and_memory_consent_required") from exc
        if not status.allowed:
            raise MemoryForbidden("memory_persistence_consent_required")

    @staticmethod
    def _content_hash(content: str) -> str:
        normalized = " ".join(content.casefold().split())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    @staticmethod
    def _audit(
        db: Session, *, action: str, memory_id: str, detail: dict, correlation_id: str | None
    ) -> None:
        db.add(
            MemoryAudit(
                at=now_iso(),
                actor="user:local",
                action=action,
                memory_id=memory_id,
                detail_json=json.dumps(detail, sort_keys=True, separators=(",", ":")),
                correlation_id=correlation_id,
            )
        )

    @staticmethod
    def _outbox(
        db: Session, *, event_type: str, memory_id: str, correlation_id: str | None
    ) -> None:
        db.add(
            MemoryOutbox(
                event_id=str(uuid4()),
                event_type=event_type,
                schema_version="1.0",
                aggregate_id=memory_id,
                occurred_at=now_iso(),
                correlation_id=correlation_id,
                actor_id="user:local",
                payload_json=json.dumps(
                    {"memory_id": memory_id}, sort_keys=True, separators=(",", ":")
                ),
            )
        )

    @staticmethod
    def _row(db: Session, memory_id: str) -> MemoryRow:
        row = db.scalar(
            select(MemoryRow).where(
                MemoryRow.memory_id == memory_id,
                MemoryRow.created_by == "user:local",
            )
        )
        if row is None or row.status == MemoryStatus.DELETED.value:
            raise MemoryNotFound()
        return row

    @staticmethod
    def _content(db: Session, row: MemoryRow) -> str:
        version = db.scalar(
            select(MemoryVersion).where(
                MemoryVersion.memory_id == row.memory_id,
                MemoryVersion.version_no == row.current_version,
            )
        )
        if version is None or version.content is None:
            raise MemoryNotFound()
        return version.content

    def _read(self, db: Session, row: MemoryRow):
        from sparkle.memory.contracts import MemoryRead

        return MemoryRead(
            memory_id=row.memory_id,
            category=row.category,
            slot=row.slot,
            scope=row.scope,
            status=row.status,
            sensitivity=row.sensitivity,
            content=self._content(db, row),
            confidence=row.confidence,
            current_version=row.current_version,
            created_at=row.created_at,
            updated_at=row.updated_at,
            approved_at=row.approved_at,
            expires_at=row.expires_at,
        )

    def propose(
        self,
        db: Session,
        payload: MemoryProposalCreate,
        *,
        correlation_id: str | None = None,
    ):
        self._require_consent(db)
        content = payload.content.strip()
        if not content:
            raise MemoryValidationError("memory_content_cannot_be_blank")
        if "\x00" in content:
            raise MemoryValidationError("memory_content_contains_null_byte")
        if payload.expires_at is not None:
            try:
                expiry = parse_iso(payload.expires_at)
            except ValueError as exc:
                raise MemoryValidationError("expires_at_must_be_timezone_aware_iso8601") from exc
            if expiry <= datetime.now(UTC):
                raise MemoryValidationError("expires_at_must_be_in_the_future")
            expires_at = expiry.astimezone(UTC).isoformat(timespec="microseconds")
        else:
            expires_at = None

        source_ref = None
        provenance_excerpt = content[:400]
        if payload.source_type == "conversation":
            from sparkle.conversations.service import (
                ConversationNotFound,
                conversation_service,
            )

            try:
                source_message = conversation_service.get_message_reference(
                    db, payload.source_ref or ""
                )
            except ConversationNotFound as exc:
                raise MemoryValidationError("conversation_source_not_found") from exc
            if source_message.role != "assistant":
                raise MemoryValidationError("conversation_source_must_be_assistant_message")
            source_ref = source_message.message_id
            provenance_excerpt = source_message.content[:400]

        stamp = now_iso()
        memory_id = str(uuid4())
        digest = self._content_hash(content)
        row = MemoryRow(
            memory_id=memory_id,
            category=payload.category.value,
            slot=payload.slot,
            scope=payload.scope,
            status=MemoryStatus.PROPOSED.value,
            sensitivity=payload.sensitivity.value,
            confidence=payload.confidence,
            pinned=0,
            current_version=1,
            match_hash=digest,
            evidence_count=1,
            created_by="user:local",
            created_at=stamp,
            updated_at=stamp,
            expires_at=expires_at,
        )
        db.add(row)
        db.flush()
        db.add(
            MemoryVersion(
                version_id=str(uuid4()),
                memory_id=memory_id,
                version_no=1,
                content=content,
                content_hash=digest,
                confidence=payload.confidence,
                change_kind="create",
                change_reason="user_submitted_for_review",
                created_by="user:local",
                created_at=stamp,
            )
        )
        db.add(
            MemoryProvenance(
                provenance_id=str(uuid4()),
                memory_id=memory_id,
                version_no=1,
                source_type=payload.source_type,
                source_ref=source_ref,
                excerpt=provenance_excerpt,
                actor="user:local",
                kind="origin",
                captured_at=stamp,
            )
        )
        self._audit(
            db,
            action="memory.proposed",
            memory_id=memory_id,
            detail={"category": row.category, "sensitivity": row.sensitivity},
            correlation_id=correlation_id,
        )
        self._outbox(
            db, event_type="memory.proposed", memory_id=memory_id, correlation_id=correlation_id
        )
        db.commit()
        db.refresh(row)
        return self._read(db, row)

    def list_memories(self, db: Session, *, status: MemoryStatus = MemoryStatus.ACTIVE):
        self._require_profile(db)
        if status not in {
            MemoryStatus.ACTIVE,
            MemoryStatus.PROPOSED,
            MemoryStatus.REJECTED,
        }:
            raise MemoryValidationError("unsupported_memory_list_status")
        rows = db.scalars(
            select(MemoryRow)
            .where(
                MemoryRow.created_by == "user:local",
                MemoryRow.status == status.value,
                (MemoryRow.expires_at.is_(None) | (MemoryRow.expires_at > now_iso())),
            )
            .order_by(MemoryRow.updated_at.desc())
        ).all()
        return [self._read(db, row) for row in rows]

    def detail(self, db: Session, memory_id: str):
        self._require_profile(db)
        from sparkle.memory.contracts import MemoryDetail, MemoryProvenanceRead

        row = self._row(db, memory_id)
        provenance = db.scalars(
            select(MemoryProvenance)
            .where(MemoryProvenance.memory_id == memory_id)
            .order_by(MemoryProvenance.captured_at)
        ).all()
        return MemoryDetail(
            **self._read(db, row).model_dump(),
            provenance=[
                MemoryProvenanceRead(
                    source_type=item.source_type,
                    source_ref=item.source_ref,
                    excerpt=item.excerpt,
                    actor=item.actor,
                    captured_at=item.captured_at,
                )
                for item in provenance
            ],
        )

    def approve(
        self, db: Session, memory_id: str, *, correlation_id: str | None = None
    ):
        self._require_consent(db)
        row = self._row(db, memory_id)
        if row.status != MemoryStatus.PROPOSED.value:
            raise MemoryStateError("only_proposed_memories_can_be_approved")
        if row.expires_at is not None and parse_iso(row.expires_at) <= datetime.now(UTC):
            raise MemoryStateError("memory_proposal_expired")
        content = self._content(db, row)
        stamp = now_iso()
        row.status = MemoryStatus.ACTIVE.value
        row.approved_at = stamp
        row.approved_by = "user:local"
        row.last_confirmed_at = stamp
        row.updated_at = stamp
        db.flush()
        db.execute(
            text("INSERT INTO mem_fts(rowid, content) VALUES (:rowid, :content)"),
            {"rowid": row.mem_pk, "content": content},
        )
        self._audit(
            db,
            action="memory.approved",
            memory_id=memory_id,
            detail={"version": row.current_version},
            correlation_id=correlation_id,
        )
        self._outbox(
            db, event_type="memory.approved", memory_id=memory_id, correlation_id=correlation_id
        )
        db.commit()
        db.refresh(row)
        return self._read(db, row)

    def reject(self, db: Session, memory_id: str, *, correlation_id: str | None = None) -> None:
        self._require_profile(db)
        row = self._row(db, memory_id)
        if row.status != MemoryStatus.PROPOSED.value:
            raise MemoryStateError("only_proposed_memories_can_be_rejected")
        row.status = MemoryStatus.REJECTED.value
        row.updated_at = now_iso()
        self._audit(
            db,
            action="memory.rejected",
            memory_id=memory_id,
            detail={"version": row.current_version},
            correlation_id=correlation_id,
        )
        self._outbox(
            db, event_type="memory.rejected", memory_id=memory_id, correlation_id=correlation_id
        )
        db.commit()

    def search(self, db: Session, query: str, *, limit: int = 20):
        self._require_profile(db)
        terms = re.findall(r"[\w]+", query.casefold(), flags=re.UNICODE)
        if not terms:
            return []
        fts_query = " AND ".join(f'"{term}"' for term in terms[:12])
        rows = db.execute(
            text(
                """
                SELECT m.memory_id, bm25(mem_fts) AS rank
                FROM mem_fts
                JOIN mem_memories AS m ON m.mem_pk = mem_fts.rowid
                WHERE mem_fts MATCH :query
                  AND m.created_by = 'user:local'
                  AND m.status = 'active'
                  AND (m.expires_at IS NULL OR m.expires_at > :now)
                ORDER BY rank
                LIMIT :limit
                """
            ),
            {"query": fts_query, "now": now_iso(), "limit": min(max(limit, 1), 50)},
        ).all()
        return [
            {"memory": self._read(db, self._row(db, memory_id)), "rank": float(rank)}
            for memory_id, rank in rows
        ]

    def delete(
        self, db: Session, memory_id: str, *, correlation_id: str | None = None
    ) -> None:
        self._require_profile(db)
        row = self._row(db, memory_id)
        stamp = now_iso()
        db.execute(text("DELETE FROM mem_fts WHERE rowid = :rowid"), {"rowid": row.mem_pk})
        db.execute(
            update(MemoryVersion)
            .where(MemoryVersion.memory_id == memory_id)
            .values(content=None, value_json=None, content_hash=None, purged_at=stamp)
        )
        db.execute(
            update(MemoryProvenance)
            .where(MemoryProvenance.memory_id == memory_id)
            .values(excerpt=None, source_ref=None)
        )
        db.execute(delete(MemoryEmbedding).where(MemoryEmbedding.memory_id == memory_id))
        row.status = MemoryStatus.DELETED.value
        row.deleted_at = stamp
        row.updated_at = stamp
        row.match_hash = None
        self._audit(
            db,
            action="memory.purged",
            memory_id=memory_id,
            detail={"versions_purged": row.current_version},
            correlation_id=correlation_id,
        )
        self._outbox(
            db, event_type="memory.purged", memory_id=memory_id, correlation_id=correlation_id
        )
        db.commit()


memory_service = MemoryService()
