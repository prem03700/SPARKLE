"""Settings and default model profiles."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from sparkle.intelligence.context import ContextPolicy
from sparkle.intelligence.contracts import ModelCategory as C
from sparkle.intelligence.registry import ModelProfile


class IntelligenceSettings(BaseSettings):
    ollama_base_url: str = "http://127.0.0.1:11434"
    allow_remote_providers: bool = False  # local-only unless explicitly enabled
    models_config_path: Path | None = None  # TOML overriding the built-in profiles
    default_timeout_seconds: float = Field(default=120.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=5)
    context_policy: ContextPolicy = ContextPolicy.ERROR
    circuit_failure_threshold: int = Field(default=3, ge=1)
    circuit_cooldown_seconds: float = Field(default=30.0, gt=0)

    model_config = SettingsConfigDict(env_prefix="SPARKLE_INTEL_", env_file=".env", extra="ignore")


class ConfigError(RuntimeError):
    pass


def default_profiles() -> list[ModelProfile]:
    """Matches models present on the dev machine (qwen3:8b, nomic-embed-text). Three workload
    profiles share one chat model: thinking for deep work, non-thinking for latency-sensitive."""
    return [
        ModelProfile(
            id="qwen3-8b-reason",
            provider="ollama",
            provider_model="qwen3:8b",
            categories=frozenset({C.GENERAL_REASONING, C.RESEARCH, C.PLANNING}),
            context_window=8192,
            max_output_tokens=4096,
            temperature=0.6,
            think=True,
            keep_alive="10m",
            priority=10,
            fallbacks=("qwen3-8b-fast",),
        ),
        ModelProfile(
            id="qwen3-8b-code",
            provider="ollama",
            provider_model="qwen3:8b",
            categories=frozenset({C.CODING}),
            context_window=8192,
            max_output_tokens=4096,
            temperature=0.2,
            think=False,
            keep_alive="10m",
            priority=10,
        ),
        ModelProfile(
            id="qwen3-8b-fast",
            provider="ollama",
            provider_model="qwen3:8b",
            categories=frozenset({C.CLASSIFICATION, C.GENERAL_REASONING, C.PLANNING}),
            context_window=4096,
            max_output_tokens=512,
            temperature=0.0,
            think=False,
            keep_alive="10m",
            priority=20,
        ),
        ModelProfile(
            id="nomic-embed",
            provider="ollama",
            provider_model="nomic-embed-text",
            categories=frozenset({C.EMBEDDINGS}),
            context_window=2048,
            max_output_tokens=1,
            supports_structured_output=False,
            embedding_dimensions=768,
            priority=10,
        ),
    ]


def load_profiles(path: Path) -> list[ModelProfile]:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        return [ModelProfile.model_validate(m) for m in raw.get("models", [])]
    except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
        raise ConfigError(f"cannot load model profiles from {path}: {type(exc).__name__}") from exc
