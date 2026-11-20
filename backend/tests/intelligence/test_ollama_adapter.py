from __future__ import annotations

import json
import os

import httpx
import pytest

from sparkle.intelligence.contracts import (
    EmbeddingRequest,
    ErrorCode,
    InferenceRequest,
    Locality,
    Message,
    ResultStatus,
    Role,
)
from sparkle.intelligence.gateway import IntelligenceGateway
from sparkle.intelligence.providers.base import ChatParams, ProviderError
from sparkle.intelligence.providers.ollama import OllamaProvider, classify_locality
from sparkle.intelligence.settings import IntelligenceSettings, default_profiles, load_profiles

from .conftest import C

pytestmark = pytest.mark.anyio


def provider_with(handler) -> OllamaProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OllamaProvider("http://127.0.0.1:11434", client=client)


def params(**kw) -> ChatParams:
    return ChatParams(
        model="qwen3:8b",
        messages=[Message(role=Role.USER, content="hi")],
        timeout=5,
        **kw,
    )


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://127.0.0.1:11434", Locality.LOCAL),
        ("http://localhost:11434", Locality.LOCAL),
        ("http://[::1]:11434", Locality.LOCAL),
        ("http://192.168.1.5:11434", Locality.REMOTE),
        ("https://ollama.example.com", Locality.REMOTE),
        ("http://127.0.0.1.evil.example:11434", Locality.REMOTE),
    ],
)
def test_locality_is_derived_from_endpoint(url: str, expected: Locality) -> None:
    assert classify_locality(url) is expected


async def test_chat_payload_has_no_tools_sets_num_ctx_and_drops_thinking() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": "hi!", "thinking": "SECRET COT"},
                "done_reason": "stop",
                "prompt_eval_count": 5,
                "eval_count": 3,
                "total_duration": 2_000_000_000,
                "eval_duration": 1_000_000_000,
            },
        )

    p = provider_with(handler)
    schema = {"type": "object"}
    resp = await p.chat(
        params(
            json_schema=schema,
            temperature=0.1,
            max_output_tokens=64,
            context_window=4096,
            think=False,
        )
    )
    assert "tools" not in seen and "functions" not in seen
    assert seen["options"] == {"temperature": 0.1, "num_predict": 64, "num_ctx": 4096}
    assert seen["format"] == schema and seen["think"] is False and seen["stream"] is False
    assert resp.text == "hi!" and resp.total_ms == 2000.0 and resp.eval_ms == 1000.0
    assert "SECRET COT" not in repr(resp)


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (404, {"error": "model 'x' not found"}, ErrorCode.MODEL_NOT_FOUND),
        (500, {"error": "boom"}, ErrorCode.PROVIDER_ERROR),
        (429, {"error": "busy"}, ErrorCode.PROVIDER_ERROR),
        (400, {"error": "bad"}, ErrorCode.INVALID_REQUEST),
        (400, {"error": "input length exceeds the context length"}, ErrorCode.CONTEXT_OVERFLOW),
    ],
)
async def test_http_errors_map_to_codes(status: int, body: dict, code: ErrorCode) -> None:
    p = provider_with(lambda r: httpx.Response(status, json=body))
    with pytest.raises(ProviderError) as ei:
        await p.chat(params())
    assert ei.value.code is code


async def test_transport_errors_map_to_unavailable_and_timeout() -> None:
    def refuse(request):
        raise httpx.ConnectError("refused")

    def slow(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ProviderError) as e1:
        await provider_with(refuse).chat(params())
    with pytest.raises(ProviderError) as e2:
        await provider_with(slow).chat(params())
    assert e1.value.code is ErrorCode.PROVIDER_UNAVAILABLE and e1.value.retryable
    assert e2.value.code is ErrorCode.TIMEOUT and e2.value.retryable


async def test_malformed_chat_response_is_provider_error() -> None:
    p = provider_with(lambda r: httpx.Response(200, json={"nope": 1}))
    with pytest.raises(ProviderError) as ei:
        await p.chat(params())
    assert ei.value.code is ErrorCode.PROVIDER_ERROR


async def test_embed_never_truncates_and_validates_shape() -> None:
    seen: dict = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2], [0.3, 0.4]]})

    p = provider_with(handler)
    out = await p.embed("nomic-embed-text", ["a", "b"], 5)
    assert seen["truncate"] is False and out.vectors == [[0.1, 0.2], [0.3, 0.4]]
    bad = provider_with(lambda r: httpx.Response(200, json={"embeddings": [[0.1]]}))
    with pytest.raises(ProviderError):
        await bad.embed("m", ["a", "b"], 5)


async def test_list_models_and_health() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.30.10"})
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "qwen3:8b",
                        "size": 5,
                        "details": {"family": "qwen3", "parameter_size": "8.2B"},
                        "capabilities": ["completion", "tools", "thinking"],
                    }
                ]
            },
        )

    p = provider_with(handler)
    models = await p.list_models()
    assert models[0].name == "qwen3:8b" and "thinking" in models[0].capabilities
    assert (await p.health()).ok


async def test_gateway_end_to_end_with_ollama_adapter_and_discovery() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/tags":
            names = ["qwen3:8b", "nomic-embed-text:latest"]
            return httpx.Response(200, json={"models": [{"name": n, "details": {}} for n in names]})
        body = json.loads(request.content)
        if path == "/api/embed":
            return httpx.Response(200, json={"embeddings": [[0.0] * 768 for _ in body["input"]]})
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": '{"ok": true}'}}
        )

    gw = IntelligenceGateway(
        IntelligenceSettings(_env_file=None), providers={"ollama": provider_with(handler)}
    )
    await gw.refresh_models()
    assert all(m.available for m in gw.list_models())
    res = await gw.infer(
        InferenceRequest.of(
            C.PLANNING, "plan", output_schema={"type": "object", "required": ["ok"]}
        )
    )
    assert res.status is ResultStatus.SUCCESS and res.data == {"ok": True}
    emb = await gw.embed(EmbeddingRequest(texts=["x"]))
    assert emb.status is ResultStatus.SUCCESS and emb.dimensions == 768


async def test_ollama_down_is_handled_safely_without_internet() -> None:
    def refuse(request):
        raise httpx.ConnectError("refused")

    gw = IntelligenceGateway(
        IntelligenceSettings(_env_file=None, max_retries=1),
        providers={"ollama": provider_with(refuse)},
    )
    await gw.refresh_models()  # must not raise
    assert not any(m.available for m in gw.list_models())
    res = await gw.infer(InferenceRequest.of(C.GENERAL_REASONING, "hi"))
    assert res.status is ResultStatus.REJECTED  # nothing eligible; no silent cloud fallback


def test_load_profiles_from_toml(tmp_path) -> None:
    f = tmp_path / "m.toml"
    f.write_text(
        '[[models]]\nid="x"\nprovider="ollama"\nprovider_model="llama3.2:3b"\n'
        'categories=["classification"]\ncontext_window=4096\nmax_output_tokens=256\n'
    )
    assert load_profiles(f)[0].id == "x"
    assert {p.id for p in default_profiles()} >= {"qwen3-8b-reason", "nomic-embed"}


@pytest.mark.live
@pytest.mark.skipif(
    os.environ.get("SPARKLE_LIVE_OLLAMA") != "1", reason="set SPARKLE_LIVE_OLLAMA=1"
)
async def test_live_ollama_structured_and_embeddings() -> None:
    gw = IntelligenceGateway(IntelligenceSettings(_env_file=None))
    await gw.refresh_models()
    schema = {
        "type": "object",
        "properties": {"label": {"enum": ["positive", "negative"]}},
        "required": ["label"],
        "additionalProperties": False,
    }
    res = await gw.infer(
        InferenceRequest.of(
            C.CLASSIFICATION,
            "Classify sentiment: 'I love this!'",
            output_schema=schema,
            timeout_seconds=180,
        )
    )
    assert res.status is ResultStatus.SUCCESS and res.data["label"] == "positive"
    emb = await gw.embed(EmbeddingRequest(texts=["hello world"], timeout_seconds=60))
    assert emb.status is ResultStatus.SUCCESS and emb.dimensions == 768
    await gw.aclose()
