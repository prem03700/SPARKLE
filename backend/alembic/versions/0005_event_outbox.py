"""Add a transactional outbox for workflow task events.

Revision ID: 0005_event_outbox
Revises: 0004_memory_engine
"""

import sqlalchemy as sa

from alembic import op

revision = "0005_event_outbox"
down_revision = "0004_memory_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sparkle_event_outbox",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("aggregate_id", sa.String(36), nullable=False),
        sa.Column("event_type", sa.String(80), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.String(40), nullable=False),
        sa.Column("published_at", sa.String(40), nullable=True),
        sa.Column("lease_owner", sa.String(128), nullable=True),
        sa.Column("lease_expires_at", sa.String(40), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "ix_sparkle_outbox_pending", "sparkle_event_outbox", ["published_at", "lease_expires_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_sparkle_outbox_pending", table_name="sparkle_event_outbox")
    op.drop_table("sparkle_event_outbox")
