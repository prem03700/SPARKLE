"""SPARKLE Intelligence Engine. Public surface for agents: IntelligenceGateway + contracts."""

from sparkle.intelligence.contracts import (
    CONTRACT_VERSION,
    EmbeddingRequest,
    EmbeddingResult,
    InferenceRequest,
    InferenceResult,
    Message,
    ModelCategory,
    ResultStatus,
    Role,
)
from sparkle.intelligence.gateway import EmbeddingInterface, IntelligenceGateway

__all__ = [
    "CONTRACT_VERSION",
    "EmbeddingInterface",
    "EmbeddingRequest",
    "EmbeddingResult",
    "InferenceRequest",
    "InferenceResult",
    "IntelligenceGateway",
    "Message",
    "ModelCategory",
    "ResultStatus",
    "Role",
]
