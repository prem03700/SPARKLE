"""Strict API contracts for user-controlled durable memory."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sparkle.common.types import Sensitivity
from sparkle.memory.types import MemoryCategory, MemoryStatus


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemoryProposalCreate(StrictModel):
    content: str = Field(min_length=1, max_length=4000)
    category: MemoryCategory = MemoryCategory.SEMANTIC
    slot: str | None = Field(default=None, max_length=120)
    scope: str = Field(default="personal", min_length=1, max_length=80)
    sensitivity: Sensitivity = Sensitivity.PERSONAL
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source_type: Literal["user_statement", "conversation"] = "user_statement"
    source_ref: str | None = Field(default=None, min_length=1, max_length=300)
    expires_at: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def source_reference_matches_type(self) -> MemoryProposalCreate:
        if self.source_type == "conversation" and self.source_ref is None:
            raise ValueError("conversation source requires source_ref")
        if self.source_type == "user_statement" and self.source_ref is not None:
            raise ValueError("user statement source cannot include source_ref")
        return self


class MemoryRead(StrictModel):
    memory_id: str
    category: MemoryCategory
    slot: str | None
    scope: str
    status: MemoryStatus
    sensitivity: Sensitivity
    content: str
    confidence: float
    current_version: int
    created_at: str
    updated_at: str
    approved_at: str | None
    expires_at: str | None


class MemoryProvenanceRead(StrictModel):
    source_type: str
    source_ref: str | None
    excerpt: str | None
    actor: str
    captured_at: str


class MemoryDetail(MemoryRead):
    provenance: list[MemoryProvenanceRead]


class MemorySearchResult(StrictModel):
    memory: MemoryRead
    rank: float
