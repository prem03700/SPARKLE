"""Durable policy, capability and approval records. Audit events are append-only."""
from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from sparkle.db.base import Base


class CapabilityGrantRow(Base):
    __tablename__ = "governance_capability_grants"

    grant_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    capability: Mapped[str] = mapped_column(String(80), nullable=False)
    granted_by: Mapped[str] = mapped_column(String(80), nullable=False)
    reason: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    revoked_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (
        CheckConstraint("actor_kind IN ('agent','system')", name="ck_gov_grant_actor_kind"),
        UniqueConstraint("actor_kind", "actor_id", "capability", "created_at", name="uq_gov_grant_record"),
        Index("ix_gov_grant_lookup", "actor_kind", "actor_id", "capability", "revoked_at"),
    )


class ActionProposalRow(Base):
    __tablename__ = "governance_action_proposals"

    proposal_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    actor_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    adapter: Mapped[str] = mapped_column(String(100), nullable=False)
    adapter_version: Mapped[str] = mapped_column(String(32), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    proposal_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    risk_class: Mapped[str] = mapped_column(String(12), nullable=False)
    requires_approval: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    rationale_summary: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint("actor_kind IN ('user','agent','system')", name="ck_gov_proposal_actor_kind"),
        CheckConstraint("risk_class IN ('low','medium','high','critical')", name="ck_gov_proposal_risk"),
        CheckConstraint("status IN ('pending_approval','ready','approved','rejected','expired','executed')", name="ck_gov_proposal_status"),
        UniqueConstraint("actor_kind", "actor_id", "idempotency_key", name="uq_gov_proposal_idempotency"),
        Index("ix_gov_proposal_status_created", "status", "created_at"),
        Index("ix_gov_proposal_actor", "actor_kind", "actor_id", "created_at"),
    )


class ApprovalGrantRow(Base):
    __tablename__ = "governance_approval_grants"

    approval_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    proposal_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("governance_action_proposals.proposal_id", ondelete="RESTRICT"), nullable=False
    )
    proposal_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    granted_by: Mapped[str] = mapped_column(String(80), nullable=False)
    issued_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str] = mapped_column(String(40), nullable=False)
    revoked_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (
        Index("ix_gov_approval_proposal", "proposal_id", "proposal_digest"),
    )


class GovernanceAuditEvent(Base):
    __tablename__ = "governance_audit_events"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(36), nullable=False)
    occurred_at: Mapped[str] = mapped_column(String(40), nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    __table_args__ = (
        Index("ix_gov_audit_subject", "subject_id", "occurred_at"),
        Index("ix_gov_audit_type", "event_type", "occurred_at"),
    )



class ApprovedWorkspaceRow(Base):
    __tablename__ = "governance_approved_workspaces"

    workspace_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    root_path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    disabled_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('active','disabled')", name="ck_gov_workspace_status"),
        Index("ix_gov_workspace_status", "status", "created_at"),
    )
