"""Ollama provider adapter (local inference by default)."""

from __future__ import annotations

import ipaddress
import math
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from sparkle.intelligence.contracts import ErrorCode, Locality
from sparkle.intelligence.providers.base import (
    ChatParams,
    ChatResponse,
    DiscoveredModel,
    EmbedResponse,
    InferenceProvider,
    ProviderError,
    ProviderHealth,
)


def _ns_to_ms(value: Any) -> float | None:
    return round(value / 1_000_000, 3) if isinstance(value, int | float) else None


def classify_locality(base_url: str) -> Locality:
    host = (urlparse(base_url).hostname or "").lower()
    if host == "localhost":
        return Locality.LOCAL
    try:
        return Locality.LOCAL if ipaddress.ip_address(host).is_loopback else Locality.REMOTE
    except ValueError:
        return Locality.REMOTE


class OllamaProvider(InferenceProvider):
    name = "ollama"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        *,
        connect_timeout: float = 3.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._connect_timeout = connect_timeout
        self._locality = classify_locality(self._base_url)
        # follow_redirects=False: a redirect must not move traffic off the audited endpoint.
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url, follow_redirects=False, trust_env=False
        )

    @property
    def locality(self) -> Locality:
        return self._locality

    async def _call(
        self, method: str, path: str, timeout: float, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        t = httpx.Timeout(timeout, connect=min(self._connect_timeout, timeout))
        try:
            resp = await self._client.request(method, self._base_url + path, json=body, timeout=t)
        except httpx.TimeoutException as exc:
            raise ProviderError(ErrorCode.TIMEOUT, f"ollama timeout on {path}") from exc
        except httpx.TransportError as exc:
            raise ProviderError(
                ErrorCode.PROVIDER_UNAVAILABLE, f"ollama unreachable ({type(exc).__name__})"
            ) from exc
        if resp.status_code >= 400:
            raise self._map_status(resp, path)
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(ErrorCode.PROVIDER_ERROR, "ollama returned non-JSON") from exc
        if not isinstance(data, dict):
            raise ProviderError(ErrorCode.PROVIDER_ERROR, "ollama returned unexpected shape")
        return data

    @staticmethod
    def _map_status(resp: httpx.Response, path: str) -> ProviderError:
        try:
            detail = str(resp.json().get("error", ""))
        except (ValueError, AttributeError):
            detail = ""
        code = resp.status_code
        low = detail.lower()
        if code == 404:
            return ProviderError(ErrorCode.MODEL_NOT_FOUND, f"ollama 404 {path}: {detail}")
        if "context length" in low or "exceeds" in low:
            return ProviderError(ErrorCode.CONTEXT_OVERFLOW, f"ollama {code}: {detail}")
        if code in (408, 429) or code >= 500:
            return ProviderError(ErrorCode.PROVIDER_ERROR, f"ollama {code}: {detail}")
        return ProviderError(ErrorCode.INVALID_REQUEST, f"ollama {code}: {detail}")

    async def health(self) -> ProviderHealth:
        start = time.perf_counter()
        try:
            await self._call("GET", "/api/version", timeout=3.0)
        except ProviderError as exc:
            return ProviderHealth(ok=False, detail=exc.message)
        return ProviderHealth(ok=True, latency_ms=round((time.perf_counter() - start) * 1000, 2))

    async def list_models(self) -> list[DiscoveredModel]:
        data = await self._call("GET", "/api/tags", timeout=5.0)
        found: list[DiscoveredModel] = []
        for m in data.get("models", []):
            d = m.get("details") or {}
            ctx = d.get("context_length")
            found.append(
                DiscoveredModel(
                    name=m.get("name", ""),
                    size_bytes=m.get("size"),
                    family=d.get("family"),
                    parameter_size=d.get("parameter_size"),
                    context_length=ctx if isinstance(ctx, int) else None,
                    capabilities=frozenset(m.get("capabilities") or []),
                )
            )
        return found

    async def chat(self, params: ChatParams) -> ChatResponse:
        # NOTE: no "tools" key, ever. Models propose text; they never get tool authority.
        messages = []
        for msg in params.messages:
            item: dict[str, Any] = {"role": msg.role.value, "content": msg.content}
            if msg.images:
                item["images"] = msg.images
            messages.append(item)
        options: dict[str, Any] = {}
        if params.temperature is not None:
            options["temperature"] = params.temperature
        if params.max_output_tokens is not None:
            options["num_predict"] = params.max_output_tokens
        if params.context_window is not None:
            options["num_ctx"] = params.context_window  # else Ollama silently uses its default
        body: dict[str, Any] = {
            "model": params.model,
            "messages": messages,
            "stream": False,
            "options": options,
        }
        if params.json_schema is not None:
            body["format"] = params.json_schema
        if params.think is not None:
            body["think"] = params.think
        if params.keep_alive is not None:
            body["keep_alive"] = params.keep_alive
        data = await self._call("POST", "/api/chat", params.timeout, body)
        message = data.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise ProviderError(ErrorCode.PROVIDER_ERROR, "ollama chat response malformed")
        # message["thinking"] is intentionally dropped: hidden reasoning is not exposed.
        return ChatResponse(
            text=message["content"],
            finish_reason=data.get("done_reason"),
            prompt_tokens=data.get("prompt_eval_count"),
            completion_tokens=data.get("eval_count"),
            total_ms=_ns_to_ms(data.get("total_duration")),
            load_ms=_ns_to_ms(data.get("load_duration")),
            eval_ms=_ns_to_ms(data.get("eval_duration")),
        )

    async def embed(self, model: str, texts: list[str], timeout: float) -> EmbedResponse:
        body = {"model": model, "input": texts, "truncate": False}  # never truncate silently
        data = await self._call("POST", "/api/embed", timeout, body)
        vectors = data.get("embeddings")
        ok = (
            isinstance(vectors, list)
            and len(vectors) == len(texts)
            and all(
                isinstance(v, list)
                and v
                and all(isinstance(x, int | float) and math.isfinite(x) for x in v)
                for v in vectors
            )
        )
        if not ok:
            raise ProviderError(ErrorCode.PROVIDER_ERROR, "ollama embed response malformed")
        return EmbedResponse(
            vectors=[[float(x) for x in v] for v in vectors],
            prompt_tokens=data.get("prompt_eval_count"),
        )

    async def aclose(self) -> None:
        await self._client.aclose()
