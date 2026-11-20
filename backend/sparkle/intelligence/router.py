"""Model Router: deterministic, explainable selection. No hidden switching.

Failover policy: candidates = [primary] + the primary's *explicitly configured* `fallbacks`
that are also eligible. Other eligible models are never used implicitly. A request that pins
`model_id` gets exactly that model and no failover.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sparkle.intelligence.contracts import ErrorCode, Locality, ModelCategory
from sparkle.intelligence.health import ModelHealthMonitor
from sparkle.intelligence.providers.base import InferenceProvider
from sparkle.intelligence.registry import ModelProfile, ModelRegistry


@dataclass(frozen=True)
class RouteQuery:
    category: ModelCategory
    model_id: str | None = None
    needs_vision: bool = False
    needs_structured: bool = False
    allow_remote: bool = False
    min_context: int = 0  # estimated prompt + reserved output


@dataclass(frozen=True)
class RoutingDecision:
    candidates: list[ModelProfile] = field(default_factory=list)
    rejected: dict[str, str] = field(default_factory=dict)
    error_code: ErrorCode = ErrorCode.NO_MODEL_AVAILABLE


class ModelRouter:
    def __init__(
        self,
        registry: ModelRegistry,
        health: ModelHealthMonitor,
        providers: dict[str, InferenceProvider],
        allow_remote_providers: bool = False,
    ) -> None:
        self._registry = registry
        self._health = health
        self._providers = providers
        self._allow_remote = allow_remote_providers

    def _reject_reason(
        self, p: ModelProfile, q: RouteQuery, check_circuit: bool = True
    ) -> str | None:
        if not p.enabled:
            return "disabled"
        if q.category not in p.categories:
            return "category mismatch"
        provider = self._providers.get(p.provider)
        if provider is None:
            return "provider not configured"
        if provider.locality is Locality.REMOTE and not (self._allow_remote and q.allow_remote):
            return "remote provider denied by policy"
        if self._registry.is_available(p.id) is False:
            return "model not available"
        if check_circuit and not self._health.peek_allowed(p.id):
            return "circuit open"
        if q.needs_vision and not p.supports_vision:
            return "no vision support"
        if q.min_context and self._registry.effective_context(p.id) < q.min_context:
            return "context window too small"
        return None

    def route(self, q: RouteQuery) -> RoutingDecision:
        rejected: dict[str, str] = {}
        if q.model_id is not None:
            p = self._registry.get(q.model_id)
            if p is None:
                return RoutingDecision(rejected={q.model_id: "unknown model"})
            reason = self._reject_reason(p, q)
            if reason:
                code = (
                    ErrorCode.POLICY_DENIED
                    if reason in ("remote provider denied by policy", "category mismatch")
                    else ErrorCode.NO_MODEL_AVAILABLE
                )
                return RoutingDecision(rejected={p.id: reason}, error_code=code)
            return RoutingDecision(candidates=[p])

        eligible: list[ModelProfile] = []
        for p in self._registry.list(q.category):
            reason = self._reject_reason(p, q)
            if reason:
                rejected[p.id] = reason
            else:
                eligible.append(p)
        if not eligible:
            return RoutingDecision(rejected=rejected)

        # Prefer native structured-output support when a schema is required, then priority.
        eligible.sort(
            key=lambda p: (
                not (p.supports_structured_output or not q.needs_structured),
                p.priority,
                p.id,
            )
        )
        primary = eligible[0]
        chain = [primary]
        eligible_ids = {p.id: p for p in eligible}
        for fid in primary.fallbacks:
            fp = eligible_ids.get(fid)
            if fp is not None and fp.id != primary.id:
                chain.append(fp)
            else:
                rejected[fid] = "fallback not eligible"
        return RoutingDecision(candidates=chain, rejected=rejected)
