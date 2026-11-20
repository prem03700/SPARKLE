"""Stable inference contracts for SPARKLE agents (SPK-CONTRACT-001 §2 envelope).

Callers depend ONLY on this module and `IntelligenceGateway`. Nothing here names a provider.
Model output is always untrusted data: results carry no executable/tool fields, and requests
reject unknown fields (so a `tools` field cannot be smuggled in).
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "1.0.0"
MAX_MESSAGES = 200
MAX_MESSAGE_CHARS = 400_000
MAX_EMBED_TEXTS = 256


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModelCategory(StrEnum):
    GENERAL_REASONING = "general_reasoning"
    CODING = "coding"
    RESEARCH = "research"
    PLANNING = "planning"
    CLASSIFICATION = "classification"
    EMBEDDINGS = "embeddings"
    VISION = "vision"
    SPEECH_RECOGNITION = "speech_recognition"
    SPEECH_GENERATION = "speech_generation"


CHAT_CATEGORIES = frozenset(
    {
        ModelCategory.GENERAL_REASONING,
        ModelCategory.CODING,
        ModelCategory.RESEARCH,
        ModelCategory.PLANNING,
        ModelCategory.CLASSIFICATION,
        ModelCategory.VISION,
    }
)


class Locality(StrEnum):
    LOCAL = "local"
    REMOTE = "remote"


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class ResultStatus(StrEnum):
    SUCCESS = "success"
    REJECTED = "rejected"
    RETRYABLE_FAILURE = "retryable_failure"
    PERMANENT_FAILURE = "permanent_failure"


class ErrorCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    NO_MODEL_AVAILABLE = "no_model_available"
    POLICY_DENIED = "policy_denied"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    CONTEXT_OVERFLOW = "context_overflow"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    MODEL_NOT_FOUND = "model_not_found"
    TIMEOUT = "timeout"
    PROVIDER_ERROR = "provider_error"
    CIRCUIT_OPEN = "circuit_open"
    VALIDATION_FAILED = "validation_failed"


class Message(_Strict):
    role: Role
    content: str = Field(max_length=MAX_MESSAGE_CHARS)
    images: list[str] = Field(default_factory=list, max_length=8, description="base64 images")


class ErrorInfo(_Strict):
    code: ErrorCode
    message: str
    retryable: bool = False


class Attempt(_Strict):
    model_id: str
    provider: str
    outcome: Literal["ok", "error", "skipped"]
    error_code: ErrorCode | None = None
    latency_ms: float = 0.0


class Usage(_Strict):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_ms: float | None = None
    load_ms: float | None = None
    eval_ms: float | None = None


class ContextReport(_Strict):
    window: int
    reserved_output: int
    estimated_prompt_tokens: int
    truncated: bool = False
    dropped_messages: int = 0


class _Envelope(_Strict):
    contract_version: str = CONTRACT_VERSION
    request_id: UUID = Field(default_factory=uuid4)
    correlation_id: UUID = Field(default_factory=uuid4)
    requested_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    actor: str = Field(default="system", min_length=1, max_length=128)

    @model_validator(mode="after")
    def _major_version(self) -> _Envelope:
        if self.contract_version.split(".")[0] != CONTRACT_VERSION.split(".")[0]:
            raise ValueError("unsupported contract major version")
        return self


class InferenceRequest(_Envelope):
    category: ModelCategory
    messages: list[Message] = Field(min_length=1, max_length=MAX_MESSAGES)
    model_id: str | None = Field(default=None, description="Pin a registered profile; no failover")
    output_schema: dict[str, Any] | None = Field(
        default=None, description="JSON Schema the response must satisfy"
    )
    max_output_tokens: int | None = Field(default=None, ge=1, le=32_768)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    timeout_seconds: float | None = Field(default=None, gt=0, le=1800)
    allow_remote: bool = Field(
        default=False, description="Necessary but not sufficient for a non-local provider"
    )

    @classmethod
    def of(
        cls,
        category: ModelCategory,
        prompt: str,
        *,
        system: str | None = None,
        **kwargs: Any,
    ) -> InferenceRequest:
        msgs = ([Message(role=Role.SYSTEM, content=system)] if system else []) + [
            Message(role=Role.USER, content=prompt)
        ]
        return cls(category=category, messages=msgs, **kwargs)


class InferenceResult(_Strict):
    contract_version: str = CONTRACT_VERSION
    request_id: UUID
    status: ResultStatus
    model_id: str | None = None
    provider: str | None = None
    text: str | None = None
    data: Any = Field(default=None, description="Schema-validated JSON when output_schema given")
    validated: bool = False
    truncated: bool = False
    output_trust: Literal["untrusted"] = "untrusted"
    usage: Usage = Field(default_factory=Usage)
    context: ContextReport | None = None
    attempts: list[Attempt] = Field(default_factory=list)
    error: ErrorInfo | None = None


class EmbeddingRequest(_Envelope):
    texts: list[str] = Field(min_length=1, max_length=MAX_EMBED_TEXTS)
    model_id: str | None = None
    timeout_seconds: float | None = Field(default=None, gt=0, le=1800)
    allow_remote: bool = False


class EmbeddingResult(_Strict):
    contract_version: str = CONTRACT_VERSION
    request_id: UUID
    status: ResultStatus
    model_id: str | None = None
    provider: str | None = None
    vectors: list[list[float]] = Field(default_factory=list)
    dimensions: int | None = None
    attempts: list[Attempt] = Field(default_factory=list)
    error: ErrorInfo | None = None


class ModelInfo(_Strict):
    """Public, secret-free view of a registered model profile."""

    id: str
    provider: str
    provider_model: str
    categories: list[ModelCategory]
    locality: Locality | None
    context_window: int
    enabled: bool
    available: bool | None = Field(description="None = never checked")
    circuit: str
