"""Shared retrieval primitives (pure functions; no tables). See ADR-0006."""

from sparkle.search.embedders import (
    Embedder,
    EmbeddingError,
    EmbeddingOutput,
    GatewayEmbedder,
    HashEmbedder,
)
from sparkle.search.fts import build_match_query, content_tokens, light_stem, tokenize
from sparkle.search.fusion import FusedHit, reciprocal_rank_fusion
from sparkle.search.vectors import (
    HAVE_NUMPY,
    VectorError,
    VectorMatrix,
    cosine,
    decode_vector,
    encode_vector,
    l2_normalize,
)

__all__ = [
    "HAVE_NUMPY",
    "Embedder",
    "EmbeddingError",
    "EmbeddingOutput",
    "FusedHit",
    "GatewayEmbedder",
    "HashEmbedder",
    "VectorError",
    "VectorMatrix",
    "build_match_query",
    "content_tokens",
    "cosine",
    "decode_vector",
    "encode_vector",
    "l2_normalize",
    "light_stem",
    "reciprocal_rank_fusion",
    "tokenize",
]
