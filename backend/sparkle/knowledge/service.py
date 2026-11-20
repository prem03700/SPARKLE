"""Local-private Knowledge Engine: explicit sources, text documents, chunks and evidence claims."""

from __future__ import annotations
import hashlib
import json
from uuid import uuid4
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session
from sparkle.common.clock import now_iso
from sparkle.identity.contracts import ConsentPurpose
from sparkle.identity.service import IdentityNotFound, identity_service
from sparkle.knowledge.contracts import ClaimCreate, DocumentIngest, SourceCreate
from sparkle.knowledge.models import (
    KnowledgeAuditRow,
    KnowledgeChunkRow,
    KnowledgeClaimRow,
    KnowledgeDocumentRow,
    KnowledgeEvidenceRow,
    KnowledgeSourceRow,
)
from sparkle.search.fts import build_match_query, tokenize

LOCAL_SCOPE = "local"
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 120
SENSITIVITY_RANK = {"normal": 0, "personal": 1, "sensitive": 2, "restricted": 3}


class KnowledgeError(Exception):
    def __init__(self, code: str, status_code: int = 400):
        self.code = code
        self.status_code = status_code
        super().__init__(code)


class KnowledgeService:
    def _require_profile(self, db: Session) -> None:
        try:
            identity_service.get_profile(db)
        except IdentityNotFound as exc:
            raise KnowledgeError("profile_required", 403) from exc

    def _require_consent(self, db: Session) -> None:
        self._require_profile(db)
        try:
            status = identity_service.consent_status(
                db, ConsentPurpose.KNOWLEDGE_PERSISTENCE, LOCAL_SCOPE
            )
        except IdentityNotFound as exc:
            raise KnowledgeError("profile_and_knowledge_consent_required", 403) from exc
        if not status.allowed:
            raise KnowledgeError("knowledge_persistence_consent_required", 403)

    @staticmethod
    def _audit(db: Session, event_type: str, subject_id: str, metadata: dict | None = None) -> None:
        db.add(
            KnowledgeAuditRow(
                event_id=str(uuid4()),
                event_type=event_type,
                actor="user:local",
                subject_id=subject_id,
                occurred_at=now_iso(),
                metadata_json=json.dumps(metadata or {}, sort_keys=True, separators=(",", ":")),
            )
        )

    @staticmethod
    def _source(db: Session, source_id: str) -> KnowledgeSourceRow:
        row = db.get(KnowledgeSourceRow, source_id)
        if row is None or row.status != "active":
            raise KnowledgeError("source_not_found", 404)
        return row

    @staticmethod
    def _chunk_ranges(content: str) -> list[tuple[int, int]]:
        ranges: list[tuple[int, int]] = []
        start = 0
        while start < len(content):
            hard_end = min(start + CHUNK_SIZE, len(content))
            end = hard_end
            if hard_end < len(content):
                floor = start + CHUNK_SIZE // 2
                boundary = max(
                    content.rfind("\n", floor, hard_end), content.rfind(" ", floor, hard_end)
                )
                if boundary > floor:
                    end = boundary + 1
            ranges.append((start, end))
            if end == len(content):
                break
            start = max(start + 1, end - CHUNK_OVERLAP)
        return ranges

    def create_source(self, db: Session, payload: SourceCreate) -> KnowledgeSourceRow:
        self._require_consent(db)
        stamp = now_iso()
        row = KnowledgeSourceRow(
            source_id=str(uuid4()),
            source_type=payload.source_type,
            title=payload.title.strip(),
            locator=payload.locator,
            sensitivity=payload.sensitivity,
            access_policy="local_private",
            status="active",
            created_by="user:local",
            created_at=stamp,
            retrieved_at=stamp,
        )
        if not row.title:
            raise KnowledgeError("source_title_required", 422)
        db.add(row)
        self._audit(
            db,
            "source.created",
            row.source_id,
            {"source_type": row.source_type, "sensitivity": row.sensitivity},
        )
        db.commit()
        db.refresh(row)
        return row

    def ingest_text(
        self, db: Session, source_id: str, payload: DocumentIngest
    ) -> tuple[KnowledgeDocumentRow, int, bool]:
        self._require_consent(db)
        self._source(db, source_id)
        content = payload.content
        if not content.strip():
            raise KnowledgeError("document_content_empty", 422)
        if "\x00" in content:
            raise KnowledgeError("document_contains_nul", 422)
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_DOCUMENT_BYTES:
            raise KnowledgeError("document_too_large", 413)
        digest = hashlib.sha256(encoded).hexdigest()
        existing = db.scalar(
            select(KnowledgeDocumentRow).where(
                KnowledgeDocumentRow.source_id == source_id,
                KnowledgeDocumentRow.content_hash == digest,
                KnowledgeDocumentRow.status == "active",
            )
        )
        if existing is not None:
            count = (
                db.scalar(
                    select(func.count())
                    .select_from(KnowledgeChunkRow)
                    .where(KnowledgeChunkRow.document_id == existing.document_id)
                )
                or 0
            )
            return existing, int(count), True
        stamp = now_iso()
        row = KnowledgeDocumentRow(
            document_id=str(uuid4()),
            source_id=source_id,
            title=payload.title.strip(),
            mime_type="text/plain; charset=utf-8",
            content_text=content,
            content_hash=digest,
            byte_size=len(encoded),
            char_count=len(content),
            status="active",
            created_at=stamp,
        )
        if not row.title:
            raise KnowledgeError("document_title_required", 422)
        db.add(row)
        db.flush()
        chunk_rows = []
        for ordinal, (start, end) in enumerate(self._chunk_ranges(content)):
            part = content[start:end]
            chunk = KnowledgeChunkRow(
                chunk_id=str(uuid4()),
                document_id=row.document_id,
                ordinal=ordinal,
                content=part,
                content_hash=hashlib.sha256(part.encode("utf-8")).hexdigest(),
                start_offset=start,
                end_offset=end,
                token_count=len(tokenize(part)),
                created_at=stamp,
            )
            db.add(chunk)
            chunk_rows.append(chunk)
        db.flush()
        for chunk in chunk_rows:
            db.execute(
                text("INSERT INTO know_fts(rowid, content) VALUES (:rowid, :content)"),
                {"rowid": chunk.chunk_pk, "content": chunk.content},
            )
        self._audit(
            db,
            "document.ingested",
            row.document_id,
            {
                "source_id": source_id,
                "chunk_count": len(chunk_rows),
                "byte_size": len(encoded),
            },
        )
        db.commit()
        db.refresh(row)
        return row, len(chunk_rows), False

    def list_sources(self, db: Session) -> list[KnowledgeSourceRow]:
        self._require_profile(db)
        return list(
            db.scalars(
                select(KnowledgeSourceRow)
                .where(KnowledgeSourceRow.status == "active")
                .order_by(KnowledgeSourceRow.created_at.desc())
            ).all()
        )

    def get_source(self, db: Session, source_id: str) -> KnowledgeSourceRow:
        self._require_profile(db)
        return self._source(db, source_id)

    def get_document(self, db: Session, document_id: str) -> tuple[KnowledgeDocumentRow, int]:
        self._require_profile(db)
        row = db.get(KnowledgeDocumentRow, document_id)
        if row is None or row.status != "active":
            raise KnowledgeError("document_not_found", 404)
        count = (
            db.scalar(
                select(func.count())
                .select_from(KnowledgeChunkRow)
                .where(KnowledgeChunkRow.document_id == document_id)
            )
            or 0
        )
        return row, int(count)

    def search(
        self, db: Session, query: str, *, limit: int = 20, max_sensitivity: str = "restricted"
    ) -> list[dict]:
        self._require_profile(db)
        if max_sensitivity not in SENSITIVITY_RANK:
            raise KnowledgeError("invalid_sensitivity_filter", 422)
        match = build_match_query(query)
        if not match:
            return []
        allowed = [
            name
            for name, rank in SENSITIVITY_RANK.items()
            if rank <= SENSITIVITY_RANK[max_sensitivity]
        ]
        sensitivity_params = {f"sensitivity_{index}": value for index, value in enumerate(allowed)}
        sensitivity_slots = ", ".join(f":{key}" for key in sensitivity_params)
        rows = (
            db.execute(
                text(f"""
            SELECT c.chunk_id, c.document_id, d.source_id, d.title AS document_title,
                   s.title AS source_title, s.sensitivity, c.ordinal, c.start_offset,
                   c.end_offset, c.content, bm25(know_fts) AS score
            FROM know_fts
            JOIN know_chunks c ON c.chunk_pk = know_fts.rowid
            JOIN know_documents d ON d.document_id = c.document_id
            JOIN know_sources s ON s.source_id = d.source_id
            WHERE know_fts MATCH :match AND d.status = 'active' AND s.status = 'active'
              AND s.sensitivity IN ({sensitivity_slots})
            ORDER BY score LIMIT :limit
        """),
                {"match": match, "limit": limit, **sensitivity_params},
            )
            .mappings()
            .all()
        )
        result = []
        for row in rows:
            result.append(
                {
                    "chunk_id": row["chunk_id"],
                    "document_id": row["document_id"],
                    "source_id": row["source_id"],
                    "document_title": row["document_title"],
                    "source_title": row["source_title"],
                    "sensitivity": row["sensitivity"],
                    "ordinal": row["ordinal"],
                    "start_offset": row["start_offset"],
                    "end_offset": row["end_offset"],
                    "excerpt": row["content"][:600],
                    "score": float(row["score"]),
                }
            )
            if len(result) >= limit:
                break
        return result

    def create_claim(self, db: Session, payload: ClaimCreate) -> KnowledgeClaimRow:
        self._require_consent(db)
        row = KnowledgeClaimRow(
            claim_id=str(uuid4()),
            statement=payload.statement.strip(),
            claim_type=payload.claim_type,
            status="unverified",
            confidence=payload.confidence,
            created_by="user:local",
            created_at=now_iso(),
        )
        if not row.statement:
            raise KnowledgeError("claim_statement_required", 422)
        db.add(row)
        db.flush()
        seen_evidence = set()
        for item in payload.evidence:
            chunk = db.scalar(
                select(KnowledgeChunkRow)
                .join(
                    KnowledgeDocumentRow,
                    KnowledgeDocumentRow.document_id == KnowledgeChunkRow.document_id,
                )
                .join(
                    KnowledgeSourceRow,
                    KnowledgeSourceRow.source_id == KnowledgeDocumentRow.source_id,
                )
                .where(
                    KnowledgeChunkRow.chunk_id == item.chunk_id,
                    KnowledgeDocumentRow.status == "active",
                    KnowledgeSourceRow.status == "active",
                )
            )
            if chunk is None:
                raise KnowledgeError("evidence_chunk_not_found", 404)
            end = item.end_offset if item.end_offset is not None else len(chunk.content)
            if item.start_offset >= end or end > len(chunk.content):
                raise KnowledgeError("evidence_offsets_out_of_range", 422)
            evidence_key = (item.chunk_id, item.relation, item.start_offset, end)
            if evidence_key in seen_evidence:
                raise KnowledgeError("duplicate_evidence_link", 422)
            seen_evidence.add(evidence_key)
            db.add(
                KnowledgeEvidenceRow(
                    evidence_id=str(uuid4()),
                    claim_id=row.claim_id,
                    chunk_id=chunk.chunk_id,
                    relation=item.relation,
                    start_offset=item.start_offset,
                    end_offset=end,
                    created_at=now_iso(),
                )
            )
        self._audit(
            db,
            "claim.created",
            row.claim_id,
            {"evidence_count": len(payload.evidence), "claim_type": row.claim_type},
        )
        db.commit()
        db.refresh(row)
        return row

    def _claim_read(self, db: Session, row: KnowledgeClaimRow) -> dict:
        records = db.execute(
            select(
                KnowledgeEvidenceRow, KnowledgeChunkRow, KnowledgeDocumentRow, KnowledgeSourceRow
            )
            .join(KnowledgeChunkRow, KnowledgeChunkRow.chunk_id == KnowledgeEvidenceRow.chunk_id)
            .join(
                KnowledgeDocumentRow,
                KnowledgeDocumentRow.document_id == KnowledgeChunkRow.document_id,
            )
            .join(
                KnowledgeSourceRow, KnowledgeSourceRow.source_id == KnowledgeDocumentRow.source_id
            )
            .where(
                KnowledgeEvidenceRow.claim_id == row.claim_id,
                KnowledgeDocumentRow.status == "active",
                KnowledgeSourceRow.status == "active",
            )
            .order_by(KnowledgeEvidenceRow.created_at)
        ).all()
        evidence = []
        for link, chunk, document, source in records:
            evidence.append(
                {
                    "evidence_id": link.evidence_id,
                    "chunk_id": chunk.chunk_id,
                    "source_id": source.source_id,
                    "source_title": source.title,
                    "document_id": document.document_id,
                    "document_title": document.title,
                    "relation": link.relation,
                    "start_offset": link.start_offset,
                    "end_offset": link.end_offset,
                    "excerpt": chunk.content[link.start_offset : link.end_offset],
                }
            )
        return {
            "claim_id": row.claim_id,
            "statement": row.statement,
            "claim_type": row.claim_type,
            "status": row.status,
            "confidence": row.confidence,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "verified_by": row.verified_by,
            "verified_at": row.verified_at,
            "evidence": evidence,
        }

    def list_claims(self, db: Session) -> list[dict]:
        self._require_profile(db)
        rows = db.scalars(
            select(KnowledgeClaimRow).order_by(KnowledgeClaimRow.created_at.desc())
        ).all()
        return [self._claim_read(db, row) for row in rows]

    def get_claim(self, db: Session, claim_id: str) -> dict:
        self._require_profile(db)
        row = db.get(KnowledgeClaimRow, claim_id)
        if row is None:
            raise KnowledgeError("claim_not_found", 404)
        return self._claim_read(db, row)

    def verify_claim(self, db: Session, claim_id: str) -> KnowledgeClaimRow:
        self._require_consent(db)
        row = db.get(KnowledgeClaimRow, claim_id)
        if row is None:
            raise KnowledgeError("claim_not_found", 404)
        if row.status != "unverified":
            raise KnowledgeError("claim_not_unverified", 409)
        supports = (
            db.scalar(
                select(func.count())
                .select_from(KnowledgeEvidenceRow)
                .where(
                    KnowledgeEvidenceRow.claim_id == claim_id,
                    KnowledgeEvidenceRow.relation == "supports",
                )
            )
            or 0
        )
        if supports == 0:
            raise KnowledgeError("supporting_evidence_required", 409)
        row.status = "verified"
        row.verified_by = "user:local"
        row.verified_at = now_iso()
        self._audit(db, "claim.verified", row.claim_id, {"evidence_count": int(supports)})
        db.commit()
        db.refresh(row)
        return row

    def reject_claim(self, db: Session, claim_id: str) -> KnowledgeClaimRow:
        self._require_consent(db)
        row = db.get(KnowledgeClaimRow, claim_id)
        if row is None:
            raise KnowledgeError("claim_not_found", 404)
        if row.status != "unverified":
            raise KnowledgeError("claim_not_unverified", 409)
        row.status = "rejected"
        row.verified_by = None
        row.verified_at = None
        self._audit(db, "claim.rejected", row.claim_id)
        db.commit()
        db.refresh(row)
        return row

    def delete_source(self, db: Session, source_id: str) -> None:
        self._require_profile(db)
        source = self._source(db, source_id)
        docs = list(
            db.scalars(
                select(KnowledgeDocumentRow).where(KnowledgeDocumentRow.source_id == source_id)
            ).all()
        )
        doc_ids = [doc.document_id for doc in docs]
        chunks = (
            list(
                db.scalars(
                    select(KnowledgeChunkRow).where(KnowledgeChunkRow.document_id.in_(doc_ids))
                ).all()
            )
            if doc_ids
            else []
        )
        chunk_ids = [chunk.chunk_id for chunk in chunks]
        impacted = (
            set(
                db.scalars(
                    select(KnowledgeEvidenceRow.claim_id).where(
                        KnowledgeEvidenceRow.chunk_id.in_(chunk_ids)
                    )
                ).all()
            )
            if chunk_ids
            else set()
        )
        for chunk in chunks:
            db.execute(text("DELETE FROM know_fts WHERE rowid = :rowid"), {"rowid": chunk.chunk_pk})
        if doc_ids:
            db.execute(
                delete(KnowledgeDocumentRow).where(KnowledgeDocumentRow.document_id.in_(doc_ids))
            )
        db.flush()
        purged_claims = 0
        for claim_id in impacted:
            remaining = (
                db.scalar(
                    select(func.count())
                    .select_from(KnowledgeEvidenceRow)
                    .where(KnowledgeEvidenceRow.claim_id == claim_id)
                )
                or 0
            )
            if remaining == 0:
                claim = db.get(KnowledgeClaimRow, claim_id)
                if claim is not None:
                    db.delete(claim)
                    purged_claims += 1
            else:
                supports = (
                    db.scalar(
                        select(func.count())
                        .select_from(KnowledgeEvidenceRow)
                        .where(
                            KnowledgeEvidenceRow.claim_id == claim_id,
                            KnowledgeEvidenceRow.relation == "supports",
                        )
                    )
                    or 0
                )
                if supports == 0:
                    claim = db.get(KnowledgeClaimRow, claim_id)
                    if claim is not None and claim.status == "verified":
                        claim.status = "unverified"
                        claim.verified_by = None
                        claim.verified_at = None
        source.status = "deleted"
        source.title = "[deleted]"
        source.locator = None
        source.deleted_at = now_iso()
        self._audit(
            db,
            "source.deleted",
            source_id,
            {
                "document_count": len(docs),
                "chunk_count": len(chunks),
                "claims_purged": purged_claims,
            },
        )
        db.commit()


knowledge_service = KnowledgeService()
