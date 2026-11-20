"""Neutral cross-module primitives for the Memory and Knowledge engines.

Nothing here owns tables or performs I/O beyond building SQLite engines. See ADR-0006.
"""

from sparkle.common.clock import Clock, iso, now_iso, parse_iso, utcnow
from sparkle.common.types import SENSITIVITY_ORDER, Actor, ActorKind, Sensitivity

__all__ = [
    "SENSITIVITY_ORDER",
    "Actor",
    "ActorKind",
    "Clock",
    "Sensitivity",
    "iso",
    "now_iso",
    "parse_iso",
    "utcnow",
]
