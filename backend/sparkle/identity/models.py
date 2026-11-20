"""Persistence models for explicit user identity. Inferred facts belong in Memory, not here."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from sparkle.db.base import Base


class IdentityProfile(Base):
    __tablename__ = "identity_profiles"

    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    preferred_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    locale: Mapped[str] = mapped_column(String(20), nullable=False, server_default="en")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, server_default="UTC")
    sensitivity: Mapped[str] = mapped_column(String(12), nullable=False, server_default="personal")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "sensitivity IN ('normal','personal','sensitive','restricted')",
            name="ck_identity_profile_sensitivity",
        ),
    )


class IdentityPreference(Base):
    __tablename__ = "identity_preferences"

    preference_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_profiles.user_id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    sensitivity: Mapped[str] = mapped_column(String(12), nullable=False)
    source: Mapped[str] = mapped_column(String(24), nullable=False)
    confirmed_at: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "key", name="uq_identity_preference_key"),
        CheckConstraint(
            "sensitivity IN ('normal','personal','sensitive','restricted')",
            name="ck_identity_preference_sensitivity",
        ),
        CheckConstraint("source = 'explicit_user'", name="ck_identity_preference_source"),
        Index("ix_identity_preferences_user", "user_id"),
    )


class IdentityConsent(Base):
    """Append-only consent decisions. The latest unexpired decision is authoritative."""

    __tablename__ = "identity_consents"

    consent_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_profiles.user_id", ondelete="CASCADE"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(80), nullable=False)
    scope: Mapped[str] = mapped_column(String(120), nullable=False)
    decision: Mapped[str] = mapped_column(String(12), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(20), nullable=False)
    recorded_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "decision IN ('granted','denied','revoked')", name="ck_identity_consent_decision"
        ),
        Index("ix_identity_consent_lookup", "user_id", "purpose", "scope", "recorded_at"),
    )
