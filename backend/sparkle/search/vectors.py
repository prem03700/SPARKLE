"""Local vector storage format and brute-force similarity search.

Storage: little-endian float32 blobs (4 bytes/dimension). Search: exact cosine similarity over an
in-memory matrix. This is *exact brute force*, not an approximate index: cost grows linearly with
the number of vectors. It is appropriate for a personal corpus; measured numbers for this machine
are in docs/releases/MEMORY_KNOWLEDGE_VERIFICATION.md. An ANN index is an explicit non-goal until
measurements show brute force is too slow (ADR-0006).

numpy is optional. With it, search is a single matrix-vector product; without it, a pure-Python
fallback returns the same ranking (parity is tested).
"""

from __future__ import annotations

import heapq
import math
import sys
from array import array
from collections.abc import Collection, Hashable, Sequence
from typing import Any

try:  # pragma: no cover - exercised by whichever environment runs the tests
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

HAVE_NUMPY = _np is not None


class VectorError(ValueError):
    """Raised for malformed vectors (wrong size, non-finite values, zero norm)."""


def encode_vector(vector: Sequence[float]) -> bytes:
    values = array("f", vector)
    for x in values:
        if not math.isfinite(x):
            raise VectorError("vector contains NaN or infinity")
    if sys.byteorder == "big":  # pragma: no cover
        values.byteswap()
    return values.tobytes()


def decode_vector(blob: bytes) -> array:
    if len(blob) % 4:
        raise VectorError("vector blob length is not a multiple of 4")
    values = array("f")
    values.frombytes(blob)
    if sys.byteorder == "big":  # pragma: no cover
        values.byteswap()
    return values


def l2_normalize(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0.0 or not math.isfinite(norm):
        raise VectorError("cannot normalise a zero or non-finite vector")
    return [x / norm for x in vector]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise VectorError(f"dimension mismatch: {len(a)} vs {len(b)}")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        raise VectorError("cosine undefined for zero vector")
    return dot / (na * nb)


class VectorMatrix:
    """Immutable matrix of L2-normalised vectors with parallel hashable keys."""

    def __init__(
        self,
        keys: Sequence[Hashable],
        blobs: Sequence[bytes],
        dimensions: int,
        *,
        use_numpy: bool | None = None,
    ) -> None:
        if len(keys) != len(blobs):
            raise VectorError("keys and vectors differ in length")
        self.dimensions = dimensions
        self.keys: list[Hashable] = list(keys)
        self._numpy = HAVE_NUMPY if use_numpy is None else (use_numpy and HAVE_NUMPY)
        rows: list[Any] = []
        for blob in blobs:
            vec = decode_vector(blob)
            if len(vec) != dimensions:
                raise VectorError(f"stored vector has {len(vec)} dims, expected {dimensions}")
            rows.append(l2_normalize(vec))
        if self._numpy:
            self._matrix = (
                _np.asarray(rows, dtype=_np.float32)
                if rows
                else _np.zeros((0, dimensions), dtype=_np.float32)
            )
        else:
            self._rows = [array("f", r) for r in rows]

    def __len__(self) -> int:
        return len(self.keys)

    def top_k(
        self,
        query: Sequence[float],
        k: int,
        *,
        allowed: Collection[Hashable] | None = None,
    ) -> list[tuple[Hashable, float]]:
        """Best `k` (key, cosine) pairs, highest first. `allowed` restricts candidates *before*
        scoring so unauthorised vectors never influence results."""
        if len(query) != self.dimensions:
            raise VectorError(f"query has {len(query)} dims, index has {self.dimensions}")
        if k <= 0 or not self.keys:
            return []
        q = l2_normalize(query)
        positions = (
            range(len(self.keys))
            if allowed is None
            else [i for i, key in enumerate(self.keys) if key in allowed]
        )
        if not len(positions):
            return []
        if self._numpy:
            query_arr = _np.asarray(q, dtype=_np.float32)
            if allowed is None:
                scores = self._matrix @ query_arr
                order = _np.argsort(-scores, kind="stable")[:k]
                return [(self.keys[int(i)], float(scores[i])) for i in order]
            idx = _np.fromiter(positions, dtype=_np.int64, count=len(positions))
            scores = self._matrix[idx] @ query_arr
            order = _np.argsort(-scores, kind="stable")[:k]
            pairs = [(self.keys[int(idx[i])], float(scores[i])) for i in order]
        else:
            qa = array("f", q)
            scored = (
                (sum(a * b for a, b in zip(qa, self._rows[i], strict=True)), self.keys[i])
                for i in positions
            )
            pairs = [(key, score) for score, key in heapq.nlargest(k, scored, key=lambda t: t[0])]
        return pairs
