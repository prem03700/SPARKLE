"""Reciprocal Rank Fusion (Cormack et al., 2009): score(d) = sum_i w_i / (k + rank_i(d)).

RRF merges rankings using ranks only, so BM25 scores (unbounded, negative in SQLite) and cosine
similarities (bounded) never need to be put on a common scale. k=60 is the commonly used default
from the original paper; it is a convention, not a value tuned for this corpus.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)


@dataclass(frozen=True)
class FusedHit(Generic[K]):
    key: K
    score: float
    ranks: Mapping[str, int] = field(default_factory=dict)  # 1-based rank per contributing list


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[K]],
    *,
    weights: Mapping[str, float] | None = None,
    k: int = 60,
) -> list[FusedHit[K]]:
    if k <= 0:
        raise ValueError("k must be positive")
    scores: dict[K, float] = {}
    ranks: dict[K, dict[str, int]] = {}
    for name, ranking in rankings.items():
        weight = 1.0 if weights is None else weights.get(name, 1.0)
        seen: set[K] = set()
        position = 0
        for key in ranking:
            if key in seen:  # a list must not vote twice for one item
                continue
            seen.add(key)
            position += 1
            scores[key] = scores.get(key, 0.0) + weight / (k + position)
            ranks.setdefault(key, {})[name] = position
    ordered = sorted(
        scores,
        key=lambda key: (-scores[key], min(ranks[key].values()), repr(key)),
    )
    return [FusedHit(key, scores[key], dict(ranks[key])) for key in ordered]
