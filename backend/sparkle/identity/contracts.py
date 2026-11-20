"""Strict API/domain contracts for explicit identity data."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sparkle.common.types import Sensitivity


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileCreate(StrictModel):
    display_name: str = Field(min_length=1, max_length=120)
    preferred_name: str | None = Field(default=None, max_length=120)
    locale: str = Field(default="en", min_length=2, max_length=20)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)


class ProfilePatch(StrictModel):
    expected_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    preferred_name: str | None = Field(default=None, max_length=120)
    locale: str | None = Field(default=None, min_length=2, max_length=20)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def require_change(self) -> ProfilePatch:
        if not (self.model_fields_set - {"expected_version"}):
            raise ValueError("at least one profile field must be supplied")
        if "display_name" in self.model_fields_set and self.display_name is None:
            raise ValueError("display_name cannot be cleared")
        if "locale" in self.model_fields_set and self.locale is None:
            raise ValueError("locale cannot be cleared")
        if "timezone" in self.model_fields_set and self.timezone is None:
            raise ValueError("timezone cannot be cleared")
        return self


class ProfileRead(StrictModel):
    user_id: str
    display_name: str
    preferred_name: str | None
    locale: str
    timezone: str
    sensitivity: Sensitivity
    version: int
    created_at: str
    updated_at: str


class PreferenceWrite(StrictModel):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_.-]*$")
    value: Any
    sensitivity: Sensitivity = Sensitivity.PERSONAL
    confirmed_by_user: Literal[True]


class PreferenceRead(StrictModel):
    preference_id: str
    key: str
    value: Any
    sensitivity: Sensitivity
    source: Literal["explicit_user"]
    confirmed_at: str
    created_at: str
    updated_at: str


class ConsentPurpose(StrEnum):
    LOCAL_MODEL_PROCESSING = "local_model_processing"
    REMOTE_MODEL_PROCESSING = "remote_model_processing"
    MEMORY_PERSISTENCE = "memory_persistence"
    KNOWLEDGE_PERSISTENCE = "knowledge_persistence"
    CONNECTOR_ACCESS = "connector_access"


class ConsentDecision(StrEnum):
    GRANTED = "granted"
    DENIED = "denied"
    REVOKED = "revoked"


class ConsentWrite(StrictModel):
    purpose: ConsentPurpose
    scope: str = Field(min_length=1, max_length=120)
    decision: ConsentDecision
    policy_version: str = Field(default="1.0", min_length=1, max_length=20)
    expires_at: str | None = None
    confirmed_by_user: Literal[True]


class ConsentRead(StrictModel):
    consent_id: str
    purpose: ConsentPurpose
    scope: str
    decision: ConsentDecision
    policy_version: str
    recorded_at: str
    expires_at: str | None


class ConsentStatus(StrictModel):
    purpose: ConsentPurpose
    scope: str
    allowed: bool
    decision: ConsentDecision | None
    expires_at: str | None
