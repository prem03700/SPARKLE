"""Add durable idempotency and recovery leases for conversation turns.

Revision ID: 0008_conversation_idempotency
Revises: 0007_conversations
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_conversation_idempotency"
down_revision = "0007_conversations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversation_turn_records",
        sa.Column("turn_id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.conversation_id", ondelete="CASCADE"), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("user_message_id", sa.String(36), sa.ForeignKey("conversation_messages.message_id", ondelete="SET NULL"), nullable=True),
        sa.Column("assistant_message_id", sa.String(36), sa.ForeignKey("conversation_messages.message_id", ondelete="SET NULL"), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("lease_expires_at", sa.String(40), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("conversation_id", "idempotency_key", name="uq_conversation_turn_idempotency"),
        sa.CheckConstraint("status IN ('pending','complete','failed')", name="ck_conversation_turn_status"),
    )
    op.create_index("ix_conversation_turns_status_lease", "conversation_turn_records", ["status", "lease_expires_at"])


def downgrade() -> None:
    op.drop_index("ix_conversation_turns_status_lease", table_name="conversation_turn_records")
    op.drop_table("conversation_turn_records")
