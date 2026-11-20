"""SQLAlchemy models for the Memory Engine (tables prefixed `mem_`).

The Alembic migration 0003 is the schema authority and is written by hand (like 0001/0002);
tests/memory/test_memory_schema.py fails if these models and the migrated schema drift apart.

Two things are deliberately NOT modelled here because SQLAlchemy cannot express them:
  * `mem_fts`  - an FTS5 virtual table, rowid == mem_memories.mem_pk. Derived data.
  * triggers   - none are used; the service maintains derived tables inside the same transaction.

Integer `mem_pk` exists because SQLite may renumber the implicit rowid of a table that lacks an
INTEGER PRIMARY KEY during VACUUM, which would silently desynchronise the FTS index.
"""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from sparkle.db.base import Base
from sparkle.memory.types import (
    ConflictKind,
    ConflictStatus,
    MemoryCategory,
    MemoryStatus,
    SourceType,
    values,
)


def _in(column: str, options: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(o) for o in options)})"


class MemoryRow(Base):
    __tablename__ = "mem_memories"

    mem_pk: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    memory_id: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    slot: Mapped[str | None] = mapped_column(String(120), nullable=True)
    scope: Mapped[str] = mapped_column(String(80), nullable=False, server_default="global")
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    sensitivity: Mapped[str] = mapped_column(String(12), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    pinned: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    match_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    last_confirmed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    approved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    occurred_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    due_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    completed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    deleted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("category", values(MemoryCategory)), name="ck_mem_category"),
        CheckConstraint(_in("status", values(MemoryStatus)), name="ck_mem_status"),
        CheckConstraint(
            _in("sensitivity", ("normal", "personal", "sensitive", "restricted")),
            name="ck_mem_sensitivity",
        ),
        CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_mem_confidence"),
        Index("ix_mem_status_category", "status", "category"),
        Index("ix_mem_slot", "scope", "category", "slot"),
        Index("ix_mem_match_hash", "match_hash"),
        Index("ix_mem_due", "due_at"),
    )


class MemoryVersion(Base):
    __tablename__ = "mem_versions"

    version_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    memory_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mem_memories.memory_id"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)  # NULL after purge
    value_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # NULL after purge
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    change_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    change_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    purged_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (
        UniqueConstraint("memory_id", "version_no", name="uq_mem_version_no"),
        CheckConstraint(
            _in("change_kind", ("create", "correct", "confirm", "supersede")),
            name="ck_mem_change_kind",
        ),
    )


class MemoryProvenance(Base):
    __tablename__ = "mem_provenance"

    provenance_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    memory_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mem_memories.memory_id"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    source_ref: Mapped[str | None] = mapped_column(String(300), nullable=True)
    excerpt: Mapped[str | None] = mapped_column(String(400), nullable=True)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, server_default="origin")
    captured_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint(_in("source_type", values(SourceType)), name="ck_mem_source_type"),
        CheckConstraint(_in("kind", ("origin", "corroboration")), name="ck_mem_prov_kind"),
        Index("ix_mem_prov_memory", "memory_id"),
    )


class MemoryConflict(Base):
    __tablename__ = "mem_conflicts"

    conflict_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    memory_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mem_memories.memory_id"), nullable=False
    )
    candidate_memory_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mem_memories.memory_id"), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(String(80), nullable=True)  # code, never content
    detected_at: Mapped[str] = mapped_column(String(40), nullable=False)
    resolved_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(20), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("kind", values(ConflictKind)), name="ck_mem_conflict_kind"),
        CheckConstraint(_in("status", values(ConflictStatus)), name="ck_mem_conflict_status"),
        Index("ix_mem_conflict_status", "status"),
        Index("ix_mem_conflict_memory", "memory_id"),
        Index("ix_mem_conflict_candidate", "candidate_memory_id"),
    )


class AgentGrant(Base):
    __tablename__ = "mem_agent_grants"

    grant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(80), nullable=False)
    categories: Mapped[str] = mapped_column(String(120), nullable=False)  # comma separated
    max_sensitivity: Mapped[str] = mapped_column(String(12), nullable=False)
    can_read: Mapped[int] = mapped_column(Integer, nullable=False)
    can_propose: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    revoked_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (
        Index(
            "uq_mem_grant_active",
            "agent_id",
            "scope",
            unique=True,
            sqlite_where=text("revoked_at IS NULL"),
        ),
    )


class MemoryEmbedding(Base):
    __tablename__ = "mem_embeddings"

    memory_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mem_memories.memory_id"), primary_key=True
    )
    model_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    vector: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class MemoryAudit(Base):
    """Who did what to which memory. Holds identifiers, counts and digests, never content."""

    __tablename__ = "mem_audit"

    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[str] = mapped_column(String(40), nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    memory_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    detail_json: Mapped[str] = mapped_column(Text, nullable=False, server_default="{}")
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        Index("ix_mem_audit_actor_action", "actor", "action", "at"),
        Index("ix_mem_audit_memory", "memory_id"),
    )


class MemoryOutbox(Base):
    """Domain events written in the same transaction as the change (INTEGRATION_CONTRACTS s5)."""

    __tablename__ = "mem_outbox"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(36), nullable=False)
    occurred_at: Mapped[str] = mapped_column(String(40), nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(120), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (Index("ix_mem_outbox_unpublished", "published_at"),)
