"""Durable governance grants, action proposals, approvals and audit."""
import sqlalchemy as sa
from alembic import op

revision = "0009_governance_engine"
down_revision = "0008_conversation_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "governance_capability_grants",
        sa.Column("grant_id", sa.String(36), primary_key=True),
        sa.Column("actor_kind", sa.String(12), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("capability", sa.String(80), nullable=False),
        sa.Column("granted_by", sa.String(80), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=True),
        sa.Column("revoked_at", sa.String(40), nullable=True),
        sa.CheckConstraint("actor_kind IN ('agent','system')", name="ck_gov_grant_actor_kind"),
        sa.UniqueConstraint("actor_kind", "actor_id", "capability", "created_at", name="uq_gov_grant_record"),
    )
    op.create_index("ix_gov_grant_lookup", "governance_capability_grants", ["actor_kind", "actor_id", "capability", "revoked_at"])
    op.create_table(
        "governance_action_proposals",
        sa.Column("proposal_id", sa.String(36), primary_key=True),
        sa.Column("actor_kind", sa.String(12), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("adapter", sa.String(100), nullable=False),
        sa.Column("adapter_version", sa.String(32), nullable=False),
        sa.Column("action_type", sa.String(64), nullable=False),
        sa.Column("proposal_digest", sa.String(64), nullable=False),
        sa.Column("risk_class", sa.String(12), nullable=False),
        sa.Column("requires_approval", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("rationale_summary", sa.String(1000), nullable=False, server_default=""),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=False),
        sa.CheckConstraint("actor_kind IN ('user','agent','system')", name="ck_gov_proposal_actor_kind"),
        sa.CheckConstraint("risk_class IN ('low','medium','high','critical')", name="ck_gov_proposal_risk"),
        sa.CheckConstraint("status IN ('pending_approval','ready','approved','rejected','expired')", name="ck_gov_proposal_status"),
    )
    op.create_index("ix_gov_proposal_status_created", "governance_action_proposals", ["status", "created_at"])
    op.create_index("ix_gov_proposal_actor", "governance_action_proposals", ["actor_kind", "actor_id", "created_at"])
    op.create_table(
        "governance_approval_grants",
        sa.Column("approval_id", sa.String(36), primary_key=True),
        sa.Column("proposal_id", sa.String(36), sa.ForeignKey("governance_action_proposals.proposal_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("proposal_digest", sa.String(64), nullable=False),
        sa.Column("granted_by", sa.String(80), nullable=False),
        sa.Column("issued_at", sa.String(40), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=False),
        sa.Column("revoked_at", sa.String(40), nullable=True),
    )
    op.create_index("ix_gov_approval_proposal", "governance_approval_grants", ["proposal_id", "proposal_digest"])
    op.create_table(
        "governance_audit_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("subject_id", sa.String(36), nullable=False),
        sa.Column("occurred_at", sa.String(40), nullable=False),
        sa.Column("correlation_id", sa.String(36), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
    )
    op.create_index("ix_gov_audit_subject", "governance_audit_events", ["subject_id", "occurred_at"])
    op.create_index("ix_gov_audit_type", "governance_audit_events", ["event_type", "occurred_at"])


def downgrade() -> None:
    op.drop_index("ix_gov_audit_type", table_name="governance_audit_events")
    op.drop_index("ix_gov_audit_subject", table_name="governance_audit_events")
    op.drop_table("governance_audit_events")
    op.drop_index("ix_gov_approval_proposal", table_name="governance_approval_grants")
    op.drop_table("governance_approval_grants")
    op.drop_index("ix_gov_proposal_actor", table_name="governance_action_proposals")
    op.drop_index("ix_gov_proposal_status_created", table_name="governance_action_proposals")
    op.drop_table("governance_action_proposals")
    op.drop_index("ix_gov_grant_lookup", table_name="governance_capability_grants")
    op.drop_table("governance_capability_grants")
