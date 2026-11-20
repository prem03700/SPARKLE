"""Make governance audit records append-only at the SQLite boundary."""
from alembic import op

revision = "0011_governance_audit_immutability"
down_revision = "0010_governance_proposal_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TRIGGER governance_audit_no_update "
        "BEFORE UPDATE ON governance_audit_events "
        "BEGIN SELECT RAISE(ABORT, 'governance audit is append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER governance_audit_no_delete "
        "BEFORE DELETE ON governance_audit_events "
        "BEGIN SELECT RAISE(ABORT, 'governance audit is append-only'); END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS governance_audit_no_delete")
    op.execute("DROP TRIGGER IF EXISTS governance_audit_no_update")
