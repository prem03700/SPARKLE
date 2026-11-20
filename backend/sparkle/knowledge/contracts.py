"""Strict Knowledge Engine API contracts."""

from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceCreate(StrictModel):
    source_type: Literal["user_note", "text_document", "imported_text"]
    title: str = Field(min_length=1, max_length=300)
    locator: str | None = Field(default=None, max_length=2048)
    sensitivity: Literal["normal", "personal", "sensitive", "restricted"] = "personal"
    confirmed_by_user: Literal[True]


class SourceRead(StrictModel):
    source_id: str
    source_type: str
    title: str
    locator: str | None
    sensitivity: str
    access_policy: str
    status: str
    created_by: str
    created_at: str
    retrieved_at: str | None


class DocumentIngest(StrictModel):
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=2_000_000)
    confirmed_by_user: Literal[True]


class DocumentRead(StrictModel):
    document_id: str
    source_id: str
    title: str
    mime_type: str
    content_hash: str
    byte_size: int
    char_count: int
    chunk_count: int
    created_at: str
    replayed: bool = False


class SearchRead(StrictModel):
    chunk_id: str
    document_id: str
    source_id: str
    document_title: str
    source_title: str
    sensitivity: str
    ordinal: int
    start_offset: int
    end_offset: int
    excerpt: str
    score: float


class EvidenceCreate(StrictModel):
    chunk_id: str = Field(min_length=36, max_length=36)
    relation: Literal["supports", "contradicts", "context"]
    start_offset: int = Field(default=0, ge=0)
    end_offset: int | None = Field(default=None, ge=1)


class ClaimCreate(StrictModel):
    statement: str = Field(min_length=5, max_length=2000)
    claim_type: Literal["fact", "hypothesis", "decision", "question"]
    confidence: float = Field(default=0.7, ge=0.0, le=1.0)
    evidence: list[EvidenceCreate] = Field(min_length=1, max_length=20)
    confirmed_by_user: Literal[True]


class EvidenceRead(StrictModel):
    evidence_id: str
    chunk_id: str
    source_id: str
    source_title: str
    document_id: str
    document_title: str
    relation: str
    start_offset: int
    end_offset: int
    excerpt: str


class ClaimRead(StrictModel):
    claim_id: str
    statement: str
    claim_type: str
    status: str
    confidence: float
    created_by: str
    created_at: str
    verified_by: str | None
    verified_at: str | None
    evidence: list[EvidenceRead]


class UserConfirm(StrictModel):
    confirmed_by_user: Literal[True]
