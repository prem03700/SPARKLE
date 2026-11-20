"""Persist approved local workspaces and executed proposal state."""
import sqlalchemy as sa
from alembic import op

revision = "0012_approved_workspaces_and_execution_state"
down_revision = "0011_governance_audit_immutability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "governance_approved_workspaces",
        sa.Column("workspace_id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False, unique=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_by", sa.String(80), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("disabled_at", sa.String(40), nullable=True),
        sa.CheckConstraint("status IN ('active','disabled')", name="ck_gov_workspace_status"),
    )
    op.create_index("ix_gov_workspace_status", "governance_approved_workspaces", ["status", "created_at"])
    with op.batch_alter_table("governance_action_proposals") as batch:
        batch.drop_constraint("ck_gov_proposal_status", type_="check")
        batch.create_check_constraint(
            "ck_gov_proposal_status",
            "status IN ('pending_approval','ready','approved','rejected','expired','executed')",
        )


def downgrade() -> None:
    with op.batch_alter_table("governance_action_proposals") as batch:
        batch.drop_constraint("ck_gov_proposal_status", type_="check")
        batch.create_check_constraint(
            "ck_gov_proposal_status",
            "status IN ('pending_approval','ready','approved','rejected','expired')",
        )
    op.drop_index("ix_gov_workspace_status", table_name="governance_approved_workspaces")
    op.drop_table("governance_approved_workspaces")
