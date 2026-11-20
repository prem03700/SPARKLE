"""Durable orchestration tables.

Revision ID: 0002_agent_orchestration
Revises: 0001_initial_baseline
"""

import sqlalchemy as sa

from alembic import op

revision = "0002_agent_orchestration"
down_revision = "0001_initial_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    if "agent_workflows" not in existing:
        op.create_table(
            "agent_workflows",
            sa.Column("workflow_id", sa.String(36), primary_key=True),
            sa.Column("idempotency_key", sa.String(128), nullable=False, unique=True),
            sa.Column("goal", sa.Text(), nullable=False),
            sa.Column("state", sa.String(32), nullable=False),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.Column("budget_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.String(40), nullable=False),
            sa.Column("updated_at", sa.String(40), nullable=False),
        )
    if "agent_tasks" not in existing:
        op.create_table(
            "agent_tasks",
            sa.Column("task_id", sa.String(36), primary_key=True),
            sa.Column(
                "workflow_id",
                sa.String(36),
                sa.ForeignKey("agent_workflows.workflow_id"),
                nullable=False,
            ),
            sa.Column("parent_task_id", sa.String(36), nullable=True),
            sa.Column("agent_id", sa.String(80), nullable=False),
            sa.Column("objective", sa.Text(), nullable=False),
            sa.Column("input_json", sa.Text(), nullable=False),
            sa.Column("dependencies_json", sa.Text(), nullable=False),
            sa.Column("depth", sa.Integer(), nullable=False),
            sa.Column("idempotency_key", sa.String(180), nullable=False, unique=True),
            sa.Column("state", sa.String(32), nullable=False),
            sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("output_json", sa.Text(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.String(40), nullable=False),
            sa.Column("updated_at", sa.String(40), nullable=False),
        )
    if "ix_agent_tasks_workflow" not in {
        idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes("agent_tasks")
    }:
        op.create_index("ix_agent_tasks_workflow", "agent_tasks", ["workflow_id"])
    if "agent_task_events" not in existing:
        op.create_table(
            "agent_task_events",
            sa.Column("event_id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("task_id", sa.String(36), nullable=False),
            sa.Column("from_state", sa.String(32), nullable=True),
            sa.Column("to_state", sa.String(32), nullable=False),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("occurred_at", sa.String(40), nullable=False),
        )


def downgrade() -> None:
    # Tables may have been created by the pre-migration development checkpoint store.
    # Preserve them rather than risk deleting existing local workflow data.
    pass
