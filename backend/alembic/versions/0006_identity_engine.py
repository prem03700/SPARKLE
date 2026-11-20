"""Create explicit user profile, confirmed preferences and append-only consent ledger.

Revision ID: 0006_identity_engine
Revises: 0005_event_outbox
"""

import sqlalchemy as sa

from alembic import op

revision = "0006_identity_engine"
down_revision = "0005_event_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "identity_profiles",
        sa.Column("user_id", sa.String(36), primary_key=True),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("preferred_name", sa.String(120), nullable=True),
        sa.Column("locale", sa.String(20), nullable=False, server_default="en"),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"),
        sa.Column("sensitivity", sa.String(12), nullable=False, server_default="personal"),
        sa.CheckConstraint(
            "sensitivity IN ('normal','personal','sensitive','restricted')",
            name="ck_identity_profile_sensitivity",
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
    )
    op.create_table(
        "identity_preferences",
        sa.Column("preference_id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id", sa.String(36), sa.ForeignKey("identity_profiles.user_id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column("sensitivity", sa.String(12), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("confirmed_at", sa.String(40), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("user_id", "key", name="uq_identity_preference_key"),
        sa.CheckConstraint(
            "sensitivity IN ('normal','personal','sensitive','restricted')",
            name="ck_identity_preference_sensitivity",
        ),
        sa.CheckConstraint("source = 'explicit_user'", name="ck_identity_preference_source"),
    )
    op.create_index("ix_identity_preferences_user", "identity_preferences", ["user_id"])
    op.create_table(
        "identity_consents",
        sa.Column("consent_id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id", sa.String(36), sa.ForeignKey("identity_profiles.user_id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("purpose", sa.String(80), nullable=False),
        sa.Column("scope", sa.String(120), nullable=False),
        sa.Column("decision", sa.String(12), nullable=False),
        sa.Column("policy_version", sa.String(20), nullable=False),
        sa.Column("recorded_at", sa.String(40), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=True),
        sa.CheckConstraint(
            "decision IN ('granted','denied','revoked')", name="ck_identity_consent_decision"
        ),
    )
    op.create_index(
        "ix_identity_consent_lookup",
        "identity_consents",
        ["user_id", "purpose", "scope", "recorded_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_identity_consent_lookup", table_name="identity_consents")
    op.drop_table("identity_consents")
    op.drop_index("ix_identity_preferences_user", table_name="identity_preferences")
    op.drop_table("identity_preferences")
    op.drop_table("identity_profiles")
