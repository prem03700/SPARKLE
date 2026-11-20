"""Model Health Monitor: per-model circuit breaker + latency stats + provider probes."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from sparkle.intelligence.contracts import ErrorCode
from sparkle.intelligence.providers.base import HEALTH_CODES, InferenceProvider, ProviderHealth


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class _Entry:
    consecutive_failures: int = 0
    opened_at: float | None = None
    probe_in_flight: bool = False
    successes: int = 0
    failures: int = 0
    last_error: ErrorCode | None = None
    latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=100))


class ModelHealthMonitor:
    def __init__(
        self,
        failure_threshold: int = 3,
        cooldown_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._entries: dict[str, _Entry] = {}
        self.provider_health: dict[str, ProviderHealth] = {}

    def _entry(self, model_id: str) -> _Entry:
        return self._entries.setdefault(model_id, _Entry())

    def state(self, model_id: str) -> CircuitState:
        e = self._entry(model_id)
        if e.opened_at is None:
            return CircuitState.CLOSED
        if self._clock() - e.opened_at >= self._cooldown:
            return CircuitState.HALF_OPEN
        return CircuitState.OPEN

    def allow(self, model_id: str) -> bool:
        """Admission check. Half-open admits exactly one probe request at a time."""
        e = self._entry(model_id)
        s = self.state(model_id)
        if s is CircuitState.CLOSED:
            return True
        if s is CircuitState.HALF_OPEN and not e.probe_in_flight:
            e.probe_in_flight = True
            return True
        return False

    def peek_allowed(self, model_id: str) -> bool:
        """Non-mutating variant for routing decisions."""
        s = self.state(model_id)
        return s is CircuitState.CLOSED or (
            s is CircuitState.HALF_OPEN and not self._entry(model_id).probe_in_flight
        )

    def record_success(self, model_id: str, latency_ms: float) -> None:
        e = self._entry(model_id)
        e.successes += 1
        e.consecutive_failures = 0
        e.opened_at = None
        e.probe_in_flight = False
        e.latencies_ms.append(latency_ms)

    def record_failure(self, model_id: str, code: ErrorCode) -> None:
        """Only provider-health failures count; bad input / bad output quality do not."""
        e = self._entry(model_id)
        e.probe_in_flight = False
        if code not in HEALTH_CODES:
            return
        e.failures += 1
        e.last_error = code
        e.consecutive_failures += 1
        if e.consecutive_failures >= self._threshold or e.opened_at is not None:
            e.opened_at = self._clock()

    def release_probe(self, model_id: str) -> None:
        self._entry(model_id).probe_in_flight = False

    def snapshot(self, model_id: str) -> dict[str, object]:
        e = self._entry(model_id)
        lat = sorted(e.latencies_ms)
        return {
            "state": self.state(model_id).value,
            "successes": e.successes,
            "failures": e.failures,
            "last_error": e.last_error.value if e.last_error else None,
            "p50_ms": lat[len(lat) // 2] if lat else None,
        }

    async def probe_providers(self, providers: dict[str, InferenceProvider]) -> None:
        for name, provider in providers.items():
            self.provider_health[name] = await provider.health()
