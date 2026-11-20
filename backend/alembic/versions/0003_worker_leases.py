"""Add task worker leases and heartbeat metadata.

Revision ID: 0003_worker_leases
Revises: 0002_agent_orchestration
"""

import sqlalchemy as sa

from alembic import op

revision = "0003_worker_leases"
down_revision = "0002_agent_orchestration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("agent_tasks")}
    if "lease_owner" not in columns:
        op.add_column("agent_tasks", sa.Column("lease_owner", sa.String(128), nullable=True))
    if "lease_expires_at" not in columns:
        op.add_column("agent_tasks", sa.Column("lease_expires_at", sa.String(40), nullable=True))
    if "heartbeat_at" not in columns:
        op.add_column("agent_tasks", sa.Column("heartbeat_at", sa.String(40), nullable=True))
    op.create_index("ix_agent_tasks_lease", "agent_tasks", ["state", "lease_expires_at"])


def downgrade() -> None:
    op.drop_index("ix_agent_tasks_lease", table_name="agent_tasks")
    op.drop_column("agent_tasks", "heartbeat_at")
    op.drop_column("agent_tasks", "lease_expires_at")
    op.drop_column("agent_tasks", "lease_owner")
