"""Initial migration baseline.

Revision ID: 0001_initial_baseline
Revises:
"""

revision = "0001_initial_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Domain tables are introduced by their owning milestones.
    pass


def downgrade() -> None:
    pass
