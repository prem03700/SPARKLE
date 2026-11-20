"""Embedding providers for the Memory and Knowledge engines.

`GatewayEmbedder` adapts the Intelligence Gateway's `EmbeddingInterface` (owned by the
Intelligence engineer); we consume its contract and never call a provider directly.

`HashEmbedder` is a deterministic TEST DOUBLE: feature hashing of words and word pairs. It has no
semantic understanding (synonyms do not match). Passing tests with it prove the retrieval
*mechanics* (storage, filtering, fusion, deletion), never retrieval *quality*.
"""

from __future__ import annotations

import hashlib
from itertools import pairwise
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from sparkle.search.fts import content_tokens, light_stem
from sparkle.search.vectors import l2_normalize


class EmbeddingError(RuntimeError):
    """Embedding could not be produced (provider down, malformed response, wrong shape)."""


@dataclass(frozen=True)
class EmbeddingOutput:
    model_id: str
    dimensions: int
    vectors: list[list[float]]


class Embedder(Protocol):
    async def embed_documents(self, texts: Sequence[str]) -> EmbeddingOutput: ...

    async def embed_queries(self, texts: Sequence[str]) -> EmbeddingOutput: ...


class HashEmbedder:
    """Deterministic, offline, NON-semantic embedder for tests (see module docstring)."""

    def __init__(self, dimensions: int = 256) -> None:
        if dimensions < 8:
            raise ValueError("dimensions must be >= 8")
        self.dimensions = dimensions
        self.model_id = f"hash-v1-{dimensions}"

    def _vector(self, text: str) -> list[float]:
        stems = [light_stem(t) for t in content_tokens(text)]
        features = [(s, 1.0) for s in stems]
        features += [(f"{a}_{b}", 0.5) for a, b in pairwise(stems)]
        vec = [0.0] * self.dimensions
        for feature, weight in features:
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            raw = int.from_bytes(digest, "little")
            sign = 1.0 if (raw >> 63) & 1 else -1.0
            vec[raw % self.dimensions] += sign * weight
        if not any(vec):
            vec[0] = 1.0  # empty/stopword-only text still needs a valid unit vector
        return l2_normalize(vec)

    async def embed_documents(self, texts: Sequence[str]) -> EmbeddingOutput:
        return EmbeddingOutput(self.model_id, self.dimensions, [self._vector(t) for t in texts])

    async def embed_queries(self, texts: Sequence[str]) -> EmbeddingOutput:
        return await self.embed_documents(texts)


class GatewayEmbedder:
    """Adapter over any object with `async embed_texts(texts, model_id=None)` returning
    `.model_id`, `.dimensions`, `.vectors` (i.e. sparkle.intelligence.EmbeddingInterface).

    Some embedding models are trained with task prefixes on documents versus queries. Prefixes are
    configuration, not hard-coded: set them to match the model in use and measure the effect.
    """

    def __init__(
        self,
        interface: Any,
        *,
        model_id: str | None = None,
        document_prefix: str = "",
        query_prefix: str = "",
        batch_size: int = 32,
    ) -> None:
        if not 1 <= batch_size <= 256:
            raise ValueError("batch_size must be within 1..256 (gateway limit)")
        self._interface = interface
        self._model_id = model_id
        self._doc_prefix = document_prefix
        self._query_prefix = query_prefix
        self._batch = batch_size

    async def _embed(self, texts: Sequence[str], prefix: str) -> EmbeddingOutput:
        model_id: str | None = None
        dimensions = 0
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch):
            batch = [prefix + t for t in texts[start : start + self._batch]]
            try:
                result = await self._interface.embed_texts(batch, model_id=self._model_id)
            except Exception as exc:  # provider/gateway failure surfaces as one error type
                raise EmbeddingError(f"embedding provider failed: {type(exc).__name__}") from exc
            if len(result.vectors) != len(batch):
                raise EmbeddingError("embedding count does not match request count")
            if model_id not in (None, result.model_id) or dimensions not in (0, result.dimensions):
                raise EmbeddingError("embedding model or dimensions changed mid-request")
            model_id, dimensions = result.model_id, result.dimensions
            for vec in result.vectors:
                if len(vec) != dimensions or not all(math.isfinite(x) for x in vec):
                    raise EmbeddingError("malformed embedding vector")
                vectors.append(list(vec))
        if model_id is None:
            return EmbeddingOutput(self._model_id or "unknown", 0, [])
        return EmbeddingOutput(model_id, dimensions, vectors)

    async def embed_documents(self, texts: Sequence[str]) -> EmbeddingOutput:
        return await self._embed(texts, self._doc_prefix)

    async def embed_queries(self, texts: Sequence[str]) -> EmbeddingOutput:
        return await self._embed(texts, self._query_prefix)
