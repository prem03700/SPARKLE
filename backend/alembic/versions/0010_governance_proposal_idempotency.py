"""Bind governance proposal retries to actor and content."""
import sqlalchemy as sa
from alembic import op

revision = "0010_governance_proposal_idempotency"
down_revision = "0009_governance_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("governance_action_proposals") as batch:
        batch.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))
    op.execute(
        "UPDATE governance_action_proposals "
        "SET idempotency_key = json_extract(payload_json, '$.idempotency_key') "
        "WHERE idempotency_key IS NULL"
    )
    with op.batch_alter_table("governance_action_proposals") as batch:
        batch.alter_column("idempotency_key", existing_type=sa.String(128), nullable=False)
        batch.create_unique_constraint(
            "uq_gov_proposal_idempotency", ["actor_kind", "actor_id", "idempotency_key"]
        )


def downgrade() -> None:
    with op.batch_alter_table("governance_action_proposals") as batch:
        batch.drop_constraint("uq_gov_proposal_idempotency", type_="unique")
        batch.drop_column("idempotency_key")
