"""Ensure Knowledge audit records are append-only on existing 0013 databases."""
from alembic import op

revision = "0014_knowledge_audit_immutability"
down_revision = "0013_knowledge_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TRIGGER IF NOT EXISTS know_audit_no_update BEFORE UPDATE ON know_audit
        BEGIN SELECT RAISE(ABORT, 'knowledge audit events are append-only'); END""")
    op.execute("""CREATE TRIGGER IF NOT EXISTS know_audit_no_delete BEFORE DELETE ON know_audit
        BEGIN SELECT RAISE(ABORT, 'knowledge audit events are append-only'); END""")


def downgrade() -> None:
    # 0013 creates the same triggers for fresh databases; preserve the invariant on downgrade.
    pass
