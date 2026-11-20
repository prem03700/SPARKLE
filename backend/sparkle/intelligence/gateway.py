"""Intelligence Gateway (public facade) + Embedding Interface.

Agents import only this and `contracts`. Everything provider-specific stays behind it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from sparkle.intelligence.context import ContextManager
from sparkle.intelligence.contracts import (
    EmbeddingRequest,
    EmbeddingResult,
    ErrorCode,
    InferenceRequest,
    InferenceResult,
    ModelCategory,
    ModelInfo,
    ResultStatus,
)
from sparkle.intelligence.health import ModelHealthMonitor
from sparkle.intelligence.inference import InferenceManager, InferencePolicy
from sparkle.intelligence.providers.base import InferenceProvider, ProviderError
from sparkle.intelligence.providers.ollama import OllamaProvider
from sparkle.intelligence.registry import ModelProfile, ModelRegistry
from sparkle.intelligence.router import ModelRouter
from sparkle.intelligence.settings import (
    ConfigError,
    IntelligenceSettings,
    default_profiles,
    load_profiles,
)
from sparkle.intelligence.validator import ResponseValidator


class IntelligenceGateway:
    def __init__(
        self,
        settings: IntelligenceSettings | None = None,
        *,
        providers: dict[str, InferenceProvider] | None = None,
        profiles: list[ModelProfile] | None = None,
    ) -> None:
        self.settings = settings or IntelligenceSettings()
        self._last_refresh = float("-inf")
        s = self.settings
        self.providers = providers or {"ollama": OllamaProvider(s.ollama_base_url)}
        for name, prov in self.providers.items():
            if prov.locality.value == "remote" and not s.allow_remote_providers:
                raise ConfigError(
                    f"provider '{name}' is not local and remote providers are disabled"
                )
        self.registry = ModelRegistry()
        if profiles is None:
            profiles = (
                load_profiles(s.models_config_path) if s.models_config_path else default_profiles()
            )
        for p in profiles:
            if p.provider not in self.providers:
                raise ConfigError(f"profile '{p.id}' references unknown provider '{p.provider}'")
            self.registry.register(p)
        if problems := self.registry.validate_fallbacks():
            raise ConfigError("; ".join(problems))
        self.health_monitor = ModelHealthMonitor(
            s.circuit_failure_threshold, s.circuit_cooldown_seconds
        )
        self.router = ModelRouter(
            self.registry, self.health_monitor, self.providers, s.allow_remote_providers
        )
        self.context = ContextManager()
        self.validator = ResponseValidator()
        self.manager = InferenceManager(
            self.providers,
            self.registry,
            self.router,
            self.health_monitor,
            context=self.context,
            validator=self.validator,
            policy=InferencePolicy(
                default_timeout_seconds=s.default_timeout_seconds,
                max_retries=s.max_retries,
                context_policy=s.context_policy,
            ),
        )

    async def _refresh_if_stale(self) -> bool:
        """Availability may be stale (e.g. Ollama started after us). Re-check at most every 5s."""
        if time.monotonic() - self._last_refresh < 5.0:
            return False
        await self.refresh_models()
        return True

    async def infer(self, request: InferenceRequest) -> InferenceResult:
        result = await self.manager.infer(request)
        if (
            result.error
            and result.error.code is ErrorCode.NO_MODEL_AVAILABLE
            and await self._refresh_if_stale()
        ):
            result = await self.manager.infer(request)
        return result

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResult:
        result = await self.manager.embed(request)
        if (
            result.error
            and result.error.code is ErrorCode.NO_MODEL_AVAILABLE
            and await self._refresh_if_stale()
        ):
            result = await self.manager.embed(request)
        return result

    async def refresh_models(self) -> None:
        """Discovery + availability check. Never raises for provider outages."""
        self._last_refresh = time.monotonic()
        for name, prov in self.providers.items():
            try:
                self.registry.apply_discovery(name, await prov.list_models())
            except ProviderError:
                self.registry.mark_provider_unreachable(name)

    def list_models(self, category: ModelCategory | None = None) -> list[ModelInfo]:
        return [
            ModelInfo(
                id=p.id,
                provider=p.provider,
                provider_model=p.provider_model,
                categories=sorted(p.categories),
                locality=self.providers[p.provider].locality,
                context_window=self.registry.effective_context(p.id),
                enabled=p.enabled,
                available=self.registry.is_available(p.id),
                circuit=self.health_monitor.state(p.id).value,
            )
            for p in self.registry.list(category)
        ]

    async def health(self) -> dict[str, Any]:
        await self.health_monitor.probe_providers(self.providers)
        return {
            "providers": {
                n: {"ok": h.ok, "latency_ms": h.latency_ms, "detail": h.detail}
                for n, h in self.health_monitor.provider_health.items()
            },
            "models": {p.id: self.health_monitor.snapshot(p.id) for p in self.registry.list()},
        }

    async def aclose(self) -> None:
        for prov in self.providers.values():
            await prov.aclose()


@dataclass(frozen=True)
class EmbeddingBatch:
    model_id: str
    dimensions: int
    vectors: list[list[float]]


class EmbeddingInterface:
    """Convenience wrapper. Always keep `model_id` next to stored vectors: vectors from
    different models are not comparable, and the gateway never fails over between them."""

    def __init__(self, gateway: IntelligenceGateway, actor: str = "system") -> None:
        self._gateway = gateway
        self._actor = actor

    async def embed_texts(self, texts: list[str], model_id: str | None = None) -> EmbeddingBatch:
        result = await self._gateway.embed(
            EmbeddingRequest(texts=texts, model_id=model_id, actor=self._actor)
        )
        if result.status is not ResultStatus.SUCCESS or result.model_id is None:
            code = result.error.code.value if result.error else "unknown"
            raise RuntimeError(f"embedding failed: {code}")
        return EmbeddingBatch(result.model_id, result.dimensions or 0, result.vectors)
