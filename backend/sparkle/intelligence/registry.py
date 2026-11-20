"""Model Registry: profiles (what we want) + discovered availability (what exists now)."""

from __future__ import annotations

import time
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sparkle.intelligence.contracts import ModelCategory
from sparkle.intelligence.providers.base import DiscoveredModel


def normalize_model_name(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


class ModelProfile(BaseModel):
    """A workload profile bound to one provider model. Several profiles may share a model
    (e.g. different `think`/temperature settings for reasoning vs classification)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    provider: str
    provider_model: str
    categories: frozenset[ModelCategory] = Field(min_length=1)
    context_window: int = Field(ge=256, le=1_048_576, description="Working window sent as num_ctx")
    max_output_tokens: int = Field(default=2048, ge=1, le=32_768)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    think: bool | None = None
    keep_alive: str | None = None
    supports_structured_output: bool = True
    supports_vision: bool = False
    priority: int = 100  # lower = preferred
    enabled: bool = True
    fallbacks: tuple[str, ...] = ()  # explicit, ordered, same-policy failover targets only
    embedding_dimensions: int | None = None

    @model_validator(mode="after")
    def _checks(self) -> ModelProfile:
        if self.id in self.fallbacks:
            raise ValueError("a profile cannot list itself as fallback")
        if self.max_output_tokens >= self.context_window:
            raise ValueError("max_output_tokens must be smaller than context_window")
        if ModelCategory.VISION in self.categories and not self.supports_vision:
            raise ValueError("vision category requires supports_vision=true")
        return self


@dataclass
class Availability:
    available: bool
    checked_at: float
    reported_context: int | None = None


class ModelRegistry:
    def __init__(self) -> None:
        self._profiles: dict[str, ModelProfile] = {}
        self._availability: dict[str, Availability] = {}

    def register(self, profile: ModelProfile) -> None:
        if profile.id in self._profiles:
            raise ValueError(f"model profile already registered: {profile.id}")
        self._profiles[profile.id] = profile

    def unregister(self, model_id: str) -> None:
        self._profiles.pop(model_id, None)
        self._availability.pop(model_id, None)

    def get(self, model_id: str) -> ModelProfile | None:
        return self._profiles.get(model_id)

    def list(
        self, category: ModelCategory | None = None, enabled_only: bool = False
    ) -> list[ModelProfile]:
        items = [
            p
            for p in self._profiles.values()
            if (category is None or category in p.categories) and (p.enabled or not enabled_only)
        ]
        return sorted(items, key=lambda p: (p.priority, p.id))

    def validate_fallbacks(self) -> list[str]:
        problems = []
        for p in self._profiles.values():
            for fid in p.fallbacks:
                if fid not in self._profiles:
                    problems.append(f"{p.id}: unknown fallback '{fid}'")
        return problems

    # --- availability -------------------------------------------------------------------
    def apply_discovery(self, provider: str, discovered: list[DiscoveredModel]) -> None:
        names = {normalize_model_name(d.name): d for d in discovered}
        now = time.monotonic()
        for p in self._profiles.values():
            if p.provider != provider:
                continue
            hit = names.get(normalize_model_name(p.provider_model))
            self._availability[p.id] = Availability(
                available=hit is not None,
                checked_at=now,
                reported_context=hit.context_length if hit else None,
            )

    def mark_provider_unreachable(self, provider: str) -> None:
        now = time.monotonic()
        for p in self._profiles.values():
            if p.provider == provider:
                self._availability[p.id] = Availability(available=False, checked_at=now)

    def is_available(self, model_id: str) -> bool | None:
        a = self._availability.get(model_id)
        return None if a is None else a.available

    def effective_context(self, model_id: str) -> int:
        """Working window, clamped to what the provider reports the model supports."""
        p = self._profiles[model_id]
        a = self._availability.get(model_id)
        if a and a.reported_context:
            return min(p.context_window, a.reported_context)
        return p.context_window
