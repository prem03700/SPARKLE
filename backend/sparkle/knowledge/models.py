"""Knowledge Engine relational records; know_fts is a derived FTS5 virtual table."""

from __future__ import annotations
from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sparkle.db.base import Base


class KnowledgeSourceRow(Base):
    __tablename__ = "know_sources"
    source_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    locator: Mapped[str | None] = mapped_column(String(2048))
    sensitivity: Mapped[str] = mapped_column(String(12), nullable=False)
    access_policy: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    retrieved_at: Mapped[str | None] = mapped_column(String(40))
    deleted_at: Mapped[str | None] = mapped_column(String(40))
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('user_note','text_document','imported_text')",
            name="ck_know_source_type",
        ),
        CheckConstraint(
            "sensitivity IN ('normal','personal','sensitive','restricted')",
            name="ck_know_source_sensitivity",
        ),
        CheckConstraint("access_policy = 'local_private'", name="ck_know_source_access"),
        CheckConstraint("status IN ('active','deleted')", name="ck_know_source_status"),
        Index("ix_know_source_status_created", "status", "created_at"),
    )


class KnowledgeDocumentRow(Base):
    __tablename__ = "know_documents"
    document_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_id: Mapped[str] = mapped_column(
        ForeignKey("know_sources.source_id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(80), nullable=False)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    deleted_at: Mapped[str | None] = mapped_column(String(40))
    __table_args__ = (
        UniqueConstraint("source_id", "content_hash", name="uq_know_document_source_hash"),
        CheckConstraint("mime_type = 'text/plain; charset=utf-8'", name="ck_know_document_mime"),
        CheckConstraint("byte_size > 0 AND char_count > 0", name="ck_know_document_size"),
        CheckConstraint("status IN ('active','deleted')", name="ck_know_document_status"),
        Index("ix_know_document_source", "source_id", "status"),
    )


class KnowledgeChunkRow(Base):
    __tablename__ = "know_chunks"
    chunk_pk: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chunk_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("know_documents.document_id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_know_chunk_ordinal"),
        CheckConstraint(
            "ordinal >= 0 AND start_offset >= 0 AND end_offset > start_offset",
            name="ck_know_chunk_offsets",
        ),
        Index("ix_know_chunk_document", "document_id", "ordinal"),
    )


class KnowledgeClaimRow(Base):
    __tablename__ = "know_claims"
    claim_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    statement: Mapped[str] = mapped_column(String(2000), nullable=False)
    claim_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    verified_by: Mapped[str | None] = mapped_column(String(80))
    verified_at: Mapped[str | None] = mapped_column(String(40))
    __table_args__ = (
        CheckConstraint(
            "claim_type IN ('fact','hypothesis','decision','question')", name="ck_know_claim_type"
        ),
        CheckConstraint(
            "status IN ('unverified','verified','rejected')", name="ck_know_claim_status"
        ),
        CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_know_claim_confidence"),
        Index("ix_know_claim_status_created", "status", "created_at"),
    )


class KnowledgeEvidenceRow(Base):
    __tablename__ = "know_evidence_links"
    evidence_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    claim_id: Mapped[str] = mapped_column(
        ForeignKey("know_claims.claim_id", ondelete="CASCADE"), nullable=False
    )
    chunk_id: Mapped[str] = mapped_column(
        ForeignKey("know_chunks.chunk_id", ondelete="CASCADE"), nullable=False
    )
    relation: Mapped[str] = mapped_column(String(16), nullable=False)
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    __table_args__ = (
        UniqueConstraint(
            "claim_id",
            "chunk_id",
            "relation",
            "start_offset",
            "end_offset",
            name="uq_know_evidence_link",
        ),
        CheckConstraint(
            "relation IN ('supports','contradicts','context')", name="ck_know_evidence_relation"
        ),
        CheckConstraint(
            "start_offset >= 0 AND end_offset > start_offset", name="ck_know_evidence_offsets"
        ),
        Index("ix_know_evidence_claim", "claim_id"),
        Index("ix_know_evidence_chunk", "chunk_id"),
    )


class KnowledgeAuditRow(Base):
    __tablename__ = "know_audit"
    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(36), nullable=False)
    occurred_at: Mapped[str] = mapped_column(String(40), nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    __table_args__ = (Index("ix_know_audit_subject", "subject_id", "occurred_at"),)
