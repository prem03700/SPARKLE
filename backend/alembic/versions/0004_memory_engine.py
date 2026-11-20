"""Memory Engine tables, FTS5 index and indexes.

Revision ID: 0004_memory_engine
Revises: 0003_worker_leases

Schema authority for sparkle.memory.models (a drift test keeps them aligned). Values are written
as literals on purpose: a migration is a frozen snapshot and must not change meaning when
application enums evolve.

Downgrade is destructive for personal data, so it refuses unless the operator sets
SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE=1 (back up first; see the runbook).
"""

import os

import sqlalchemy as sa

from alembic import op

revision = "0004_memory_engine"
down_revision = "0003_worker_leases"
branch_labels = None
depends_on = None

CATEGORIES = "('identity','semantic','episodic','procedural','prospective')"
STATUSES = "('proposed','active','superseded','rejected','expired','completed','deleted')"
SENSITIVITIES = "('normal','personal','sensitive','restricted')"
SOURCE_TYPES = "('user_statement','conversation','document','agent','import','system')"


def upgrade() -> None:
    op.create_table(
        "mem_memories",
        sa.Column("mem_pk", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("memory_id", sa.String(36), nullable=False, unique=True),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("slot", sa.String(120), nullable=True),
        sa.Column("scope", sa.String(80), nullable=False, server_default="global"),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("sensitivity", sa.String(12), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("pinned", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("match_hash", sa.String(64), nullable=True),
        sa.Column("evidence_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("last_confirmed_at", sa.String(40), nullable=True),
        sa.Column("approved_at", sa.String(40), nullable=True),
        sa.Column("approved_by", sa.String(120), nullable=True),
        sa.Column("occurred_at", sa.String(40), nullable=True),
        sa.Column("due_at", sa.String(40), nullable=True),
        sa.Column("expires_at", sa.String(40), nullable=True),
        sa.Column("completed_at", sa.String(40), nullable=True),
        sa.Column("deleted_at", sa.String(40), nullable=True),
        sa.CheckConstraint(f"category IN {CATEGORIES}", name="ck_mem_category"),
        sa.CheckConstraint(f"status IN {STATUSES}", name="ck_mem_status"),
        sa.CheckConstraint(f"sensitivity IN {SENSITIVITIES}", name="ck_mem_sensitivity"),
        sa.CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_mem_confidence"),
    )
    op.create_index("ix_mem_status_category", "mem_memories", ["status", "category"])
    op.create_index("ix_mem_slot", "mem_memories", ["scope", "category", "slot"])
    op.create_index("ix_mem_match_hash", "mem_memories", ["match_hash"])
    op.create_index("ix_mem_due", "mem_memories", ["due_at"])

    op.create_table(
        "mem_versions",
        sa.Column("version_id", sa.String(36), primary_key=True),
        sa.Column("memory_id", sa.String(36), sa.ForeignKey("mem_memories.memory_id"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("value_json", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("change_kind", sa.String(16), nullable=False),
        sa.Column("change_reason", sa.String(200), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("purged_at", sa.String(40), nullable=True),
        sa.UniqueConstraint("memory_id", "version_no", name="uq_mem_version_no"),
        sa.CheckConstraint(
            "change_kind IN ('create','correct','confirm','supersede')", name="ck_mem_change_kind"
        ),
    )

    op.create_table(
        "mem_provenance",
        sa.Column("provenance_id", sa.String(36), primary_key=True),
        sa.Column("memory_id", sa.String(36), sa.ForeignKey("mem_memories.memory_id"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("source_ref", sa.String(300), nullable=True),
        sa.Column("excerpt", sa.String(400), nullable=True),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="origin"),
        sa.Column("captured_at", sa.String(40), nullable=False),
        sa.CheckConstraint(f"source_type IN {SOURCE_TYPES}", name="ck_mem_source_type"),
        sa.CheckConstraint("kind IN ('origin','corroboration')", name="ck_mem_prov_kind"),
    )
    op.create_index("ix_mem_prov_memory", "mem_provenance", ["memory_id"])

    op.create_table(
        "mem_conflicts",
        sa.Column("conflict_id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("memory_id", sa.String(36), sa.ForeignKey("mem_memories.memory_id"), nullable=False),
        sa.Column(
            "candidate_memory_id",
            sa.String(36),
            sa.ForeignKey("mem_memories.memory_id"),
            nullable=False,
        ),
        sa.Column("reason", sa.String(80), nullable=True),
        sa.Column("detected_at", sa.String(40), nullable=False),
        sa.Column("resolved_at", sa.String(40), nullable=True),
        sa.Column("resolved_by", sa.String(120), nullable=True),
        sa.Column("resolution", sa.String(20), nullable=True),
        sa.CheckConstraint("kind IN ('contradiction','duplicate')", name="ck_mem_conflict_kind"),
        sa.CheckConstraint(
            "status IN ('open','resolved','dismissed')", name="ck_mem_conflict_status"
        ),
    )
    op.create_index("ix_mem_conflict_status", "mem_conflicts", ["status"])
    op.create_index("ix_mem_conflict_memory", "mem_conflicts", ["memory_id"])
    op.create_index("ix_mem_conflict_candidate", "mem_conflicts", ["candidate_memory_id"])

    op.create_table(
        "mem_agent_grants",
        sa.Column("grant_id", sa.String(36), primary_key=True),
        sa.Column("agent_id", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(80), nullable=False),
        sa.Column("categories", sa.String(120), nullable=False),
        sa.Column("max_sensitivity", sa.String(12), nullable=False),
        sa.Column("can_read", sa.Integer(), nullable=False),
        sa.Column("can_propose", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=True),
        sa.Column("revoked_at", sa.String(40), nullable=True),
    )
    op.create_index(
        "uq_mem_grant_active",
        "mem_agent_grants",
        ["agent_id", "scope"],
        unique=True,
        sqlite_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "mem_embeddings",
        sa.Column("memory_id", sa.String(36), sa.ForeignKey("mem_memories.memory_id"), primary_key=True),
        sa.Column("model_id", sa.String(120), primary_key=True),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
    )

    op.create_table(
        "mem_audit",
        sa.Column("audit_id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("memory_id", sa.String(36), nullable=True),
        sa.Column("detail_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("correlation_id", sa.String(64), nullable=True),
    )
    op.create_index("ix_mem_audit_actor_action", "mem_audit", ["actor", "action", "at"])
    op.create_index("ix_mem_audit_memory", "mem_audit", ["memory_id"])

    op.create_table(
        "mem_outbox",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False),
        sa.Column("aggregate_id", sa.String(36), nullable=False),
        sa.Column("occurred_at", sa.String(40), nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=True),
        sa.Column("actor_id", sa.String(120), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("published_at", sa.String(40), nullable=True),
    )
    op.create_index("ix_mem_outbox_unpublished", "mem_outbox", ["published_at"])

    # Derived full-text index over the current content of ACTIVE memories. rowid == mem_pk.
    # Rebuildable from mem_versions at any time (see the runbook).
    op.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS mem_fts USING fts5("
        "content, tokenize='porter unicode61 remove_diacritics 2')"
    )


def downgrade() -> None:
    if os.environ.get("SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE") != "1":
        raise RuntimeError(
            "Refusing to drop Memory Engine tables: this irreversibly deletes personal memory. "
            "Back up the database, then set SPARKLE_ALLOW_DESTRUCTIVE_DOWNGRADE=1 to proceed."
        )
    op.execute("DROP TABLE IF EXISTS mem_fts")
    for table in (
        "mem_outbox",
        "mem_audit",
        "mem_embeddings",
        "mem_agent_grants",
        "mem_conflicts",
        "mem_provenance",
        "mem_versions",
        "mem_memories",
    ):
        op.drop_table(table)
