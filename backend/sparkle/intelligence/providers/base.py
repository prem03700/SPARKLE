"""Provider adapter interface. Only Provider Adapters may speak a vendor protocol.

Rules every adapter MUST follow (enforced by tests/intelligence/test_provider_contract.py):
- `locality` is derived from the real endpoint, never self-declared.
- Never send tool/function definitions to a model (models cannot authorize tool execution).
- Raise `ProviderError` with a sanitized message; never include prompts, completions or secrets.
- Honor the per-call timeout; do not retry internally (retry policy lives in InferenceManager).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from sparkle.intelligence.contracts import ErrorCode, Locality, Message
from sparkle.intelligence.redaction import redact

FAILOVER_CODES = frozenset(
    {
        ErrorCode.PROVIDER_UNAVAILABLE,
        ErrorCode.TIMEOUT,
        ErrorCode.PROVIDER_ERROR,
        ErrorCode.MODEL_NOT_FOUND,
    }
)
RETRYABLE_CODES = frozenset(
    {ErrorCode.PROVIDER_UNAVAILABLE, ErrorCode.TIMEOUT, ErrorCode.PROVIDER_ERROR}
)
# Failures that say something about provider health (vs. model output quality or bad input).
HEALTH_CODES = RETRYABLE_CODES


class ProviderError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        self.code = code
        self.message = redact(message)
        self.retryable = code in RETRYABLE_CODES
        super().__init__(f"{code.value}: {self.message}")


@dataclass(frozen=True)
class ChatParams:
    model: str
    messages: list[Message]
    timeout: float
    json_schema: dict[str, Any] | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    context_window: int | None = None
    think: bool | None = None
    keep_alive: str | None = None


@dataclass(frozen=True)
class ChatResponse:
    text: str
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_ms: float | None = None
    load_ms: float | None = None
    eval_ms: float | None = None


@dataclass(frozen=True)
class EmbedResponse:
    vectors: list[list[float]]
    prompt_tokens: int | None = None


@dataclass(frozen=True)
class DiscoveredModel:
    name: str
    size_bytes: int | None = None
    family: str | None = None
    parameter_size: str | None = None
    context_length: int | None = None
    capabilities: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class ProviderHealth:
    ok: bool
    latency_ms: float | None = None
    detail: str = ""


class InferenceProvider(ABC):
    name: str

    @property
    @abstractmethod
    def locality(self) -> Locality: ...

    @abstractmethod
    async def health(self) -> ProviderHealth: ...

    @abstractmethod
    async def list_models(self) -> list[DiscoveredModel]: ...

    @abstractmethod
    async def chat(self, params: ChatParams) -> ChatResponse: ...

    @abstractmethod
    async def embed(self, model: str, texts: list[str], timeout: float) -> EmbedResponse: ...

    async def transcribe(self, model: str, audio: bytes, timeout: float) -> str:
        raise ProviderError(ErrorCode.UNSUPPORTED_CAPABILITY, f"{self.name}: no speech recognition")

    async def synthesize(self, model: str, text: str, timeout: float) -> bytes:
        raise ProviderError(ErrorCode.UNSUPPORTED_CAPABILITY, f"{self.name}: no speech generation")

    async def aclose(self) -> None:
        return None
