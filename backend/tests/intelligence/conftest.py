from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from sparkle.intelligence.contracts import ErrorCode, Locality, ModelCategory
from sparkle.intelligence.gateway import IntelligenceGateway
from sparkle.intelligence.providers.base import (
    ChatParams,
    ChatResponse,
    DiscoveredModel,
    EmbedResponse,
    InferenceProvider,
    ProviderError,
    ProviderHealth,
)
from sparkle.intelligence.registry import ModelProfile
from sparkle.intelligence.settings import IntelligenceSettings

C = ModelCategory


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeProvider(InferenceProvider):
    """Scripted provider. `script` items: ChatResponse | ProviderError | callable(params)."""

    def __init__(self, name: str = "ollama", locality: Locality = Locality.LOCAL) -> None:
        self.name = name
        self._locality = locality
        self.script: list[Any] = []
        self.calls: list[ChatParams] = []
        self.embed_calls: list[tuple[str, list[str]]] = []
        self.models: list[DiscoveredModel] = []
        self.embed_dim = 4

    @property
    def locality(self) -> Locality:
        return self._locality

    def push(self, *items: Any) -> None:
        self.script.extend(items)

    async def health(self) -> ProviderHealth:
        return ProviderHealth(ok=True, latency_ms=1.0)

    async def list_models(self) -> list[DiscoveredModel]:
        return self.models

    async def chat(self, params: ChatParams) -> ChatResponse:
        self.calls.append(params)
        item = self.script.pop(0) if self.script else ChatResponse(text="ok")
        if callable(item):
            item = item(params)
        if isinstance(item, Exception):
            raise item
        return item

    async def embed(self, model: str, texts: list[str], timeout: float) -> EmbedResponse:
        self.embed_calls.append((model, texts))
        item = self.script.pop(0) if self.script else None
        if isinstance(item, Exception):
            raise item
        return EmbedResponse(vectors=[[0.1] * self.embed_dim for _ in texts])


def profile(id: str, cats: set[ModelCategory], **kw: Any) -> ModelProfile:
    kw.setdefault("provider", "ollama")
    kw.setdefault("provider_model", id)
    kw.setdefault("context_window", 4096)
    return ModelProfile(id=id, categories=frozenset(cats), **kw)


async def _no_sleep(_: float) -> None:
    return None


def make_gateway(
    provider: FakeProvider | None = None,
    profiles: list[ModelProfile] | None = None,
    **settings: Any,
) -> tuple[IntelligenceGateway, FakeProvider]:
    provider = provider or FakeProvider()
    profiles = profiles or [profile("m1", {C.GENERAL_REASONING, C.CODING})]
    gw = IntelligenceGateway(
        IntelligenceSettings(_env_file=None, **settings),
        providers={provider.name: provider},
        profiles=profiles,
    )
    gw.manager._sleep = _no_sleep
    return gw, provider


def err(code: ErrorCode, msg: str = "boom") -> ProviderError:
    return ProviderError(code, msg)


Factory = Callable[..., tuple[IntelligenceGateway, FakeProvider]]
