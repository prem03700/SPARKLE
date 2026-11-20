"""Knowledge sources, text documents, chunks, claims and evidence links.

Revision ID: 0013_knowledge_engine
Revises: 0012_approved_workspaces_and_execution_state
"""
import os
from alembic import op
import sqlalchemy as sa

revision = "0013_knowledge_engine"
down_revision = "0012_approved_workspaces_and_execution_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "know_sources",
        sa.Column("source_id", sa.String(36), primary_key=True),
        sa.Column("source_type", sa.String(24), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("locator", sa.String(2048), nullable=True),
        sa.Column("sensitivity", sa.String(12), nullable=False),
        sa.Column("access_policy", sa.String(24), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_by", sa.String(80), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("retrieved_at", sa.String(40), nullable=True),
        sa.Column("deleted_at", sa.String(40), nullable=True),
        sa.CheckConstraint("source_type IN ('user_note','text_document','imported_text')", name="ck_know_source_type"),
        sa.CheckConstraint("sensitivity IN ('normal','personal','sensitive','restricted')", name="ck_know_source_sensitivity"),
        sa.CheckConstraint("access_policy = 'local_private'", name="ck_know_source_access"),
        sa.CheckConstraint("status IN ('active','deleted')", name="ck_know_source_status"),
    )
    op.create_index("ix_know_source_status_created", "know_sources", ["status", "created_at"])

    op.create_table(
        "know_documents",
        sa.Column("document_id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("know_sources.source_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("mime_type", sa.String(80), nullable=False),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("deleted_at", sa.String(40), nullable=True),
        sa.UniqueConstraint("source_id", "content_hash", name="uq_know_document_source_hash"),
        sa.CheckConstraint("mime_type = 'text/plain; charset=utf-8'", name="ck_know_document_mime"),
        sa.CheckConstraint("byte_size > 0 AND char_count > 0", name="ck_know_document_size"),
        sa.CheckConstraint("status IN ('active','deleted')", name="ck_know_document_status"),
    )
    op.create_index("ix_know_document_source", "know_documents", ["source_id", "status"])

    op.create_table(
        "know_chunks",
        sa.Column("chunk_pk", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("chunk_id", sa.String(36), nullable=False, unique=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("know_documents.document_id", ondelete="CASCADE"), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_know_chunk_ordinal"),
        sa.CheckConstraint("ordinal >= 0 AND start_offset >= 0 AND end_offset > start_offset", name="ck_know_chunk_offsets"),
    )
    op.create_index("ix_know_chunk_document", "know_chunks", ["document_id", "ordinal"])

    op.create_table(
        "know_claims",
        sa.Column("claim_id", sa.String(36), primary_key=True),
        sa.Column("statement", sa.String(2000), nullable=False),
        sa.Column("claim_type", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("created_by", sa.String(80), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("verified_by", sa.String(80), nullable=True),
        sa.Column("verified_at", sa.String(40), nullable=True),
        sa.CheckConstraint("claim_type IN ('fact','hypothesis','decision','question')", name="ck_know_claim_type"),
        sa.CheckConstraint("status IN ('unverified','verified','rejected')", name="ck_know_claim_status"),
        sa.CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_know_claim_confidence"),
    )
    op.create_index("ix_know_claim_status_created", "know_claims", ["status", "created_at"])

    op.create_table(
        "know_evidence_links",
        sa.Column("evidence_id", sa.String(36), primary_key=True),
        sa.Column("claim_id", sa.String(36), sa.ForeignKey("know_claims.claim_id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_id", sa.String(36), sa.ForeignKey("know_chunks.chunk_id", ondelete="CASCADE"), nullable=False),
        sa.Column("relation", sa.String(16), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("claim_id", "chunk_id", "relation", "start_offset", "end_offset", name="uq_know_evidence_link"),
        sa.CheckConstraint("relation IN ('supports','contradicts','context')", name="ck_know_evidence_relation"),
        sa.CheckConstraint("start_offset >= 0 AND end_offset > start_offset", name="ck_know_evidence_offsets"),
    )
    op.create_index("ix_know_evidence_claim", "know_evidence_links", ["claim_id"])
    op.create_index("ix_know_evidence_chunk", "know_evidence_links", ["chunk_id"])

    op.create_table(
        "know_audit",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("subject_id", sa.String(36), nullable=False),
        sa.Column("occurred_at", sa.String(40), nullable=False),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
    )
    op.create_index("ix_know_audit_subject", "know_audit", ["subject_id", "occurred_at"])
    op.execute("""CREATE TRIGGER know_audit_no_update BEFORE UPDATE ON know_audit
        BEGIN SELECT RAISE(ABORT, 'knowledge audit events are append-only'); END""")
    op.execute("""CREATE TRIGGER know_audit_no_delete BEFORE DELETE ON know_audit
        BEGIN SELECT RAISE(ABORT, 'knowledge audit events are append-only'); END""")
    op.execute("CREATE VIRTUAL TABLE IF NOT EXISTS know_fts USING fts5(content, tokenize='porter unicode61 remove_diacritics 2')")


def downgrade() -> None:
    if os.environ.get("SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE") != "1":
        raise RuntimeError("Refusing to drop Knowledge Engine source content. Back up first, then set SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE=1 only for a disposable database.")
    op.execute("DROP TABLE IF EXISTS know_fts")
    for table in ("know_audit", "know_evidence_links", "know_claims", "know_chunks", "know_documents", "know_sources"):
        op.drop_table(table)
