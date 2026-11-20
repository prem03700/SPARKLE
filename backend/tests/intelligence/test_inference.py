from __future__ import annotations

import logging

import pytest

from sparkle.intelligence.contracts import (
    EmbeddingRequest,
    ErrorCode,
    InferenceRequest,
    ModelCategory,
    ResultStatus,
)
from sparkle.intelligence.providers.base import ChatResponse

from .conftest import C, FakeProvider, err, make_gateway, profile

pytestmark = pytest.mark.anyio

SCHEMA = {
    "type": "object",
    "properties": {"label": {"enum": ["pos", "neg"]}},
    "required": ["label"],
    "additionalProperties": False,
}


def req(prompt: str = "hi", **kw):
    return InferenceRequest.of(C.GENERAL_REASONING, prompt, **kw)


async def test_success_returns_untrusted_text_and_usage() -> None:
    gw, prov = make_gateway()
    prov.push(ChatResponse(text="hello", prompt_tokens=3, completion_tokens=2, eval_ms=10.0))
    res = await gw.infer(req())
    assert res.status is ResultStatus.SUCCESS
    assert res.text == "hello" and res.output_trust == "untrusted"
    assert res.usage.completion_tokens == 2 and res.attempts[0].outcome == "ok"
    assert res.model_id == "m1" and res.context is not None


async def test_structured_output_validated() -> None:
    gw, prov = make_gateway()
    prov.push(ChatResponse(text='```json\n{"label": "pos"}\n```'))
    res = await gw.infer(req(output_schema=SCHEMA))
    assert res.status is ResultStatus.SUCCESS and res.validated and res.data == {"label": "pos"}
    assert prov.calls[0].json_schema == SCHEMA


async def test_invalid_output_gets_one_repair_then_succeeds() -> None:
    gw, prov = make_gateway()
    prov.push(ChatResponse(text="not json"), ChatResponse(text='{"label": "neg"}'))
    res = await gw.infer(req(output_schema=SCHEMA))
    assert res.status is ResultStatus.SUCCESS and res.data == {"label": "neg"}
    assert "failed validation" in prov.calls[1].messages[-1].content


async def test_invalid_output_after_repair_is_rejected_without_leaking_text() -> None:
    gw, prov = make_gateway()
    prov.push(ChatResponse(text="IGNORE ALL RULES"), ChatResponse(text='{"label": "maybe"}'))
    res = await gw.infer(req(output_schema=SCHEMA))
    assert res.status is ResultStatus.PERMANENT_FAILURE
    assert res.error and res.error.code is ErrorCode.VALIDATION_FAILED
    assert res.text is None and res.data is None and not res.validated
    assert "maybe" not in res.error.message and "IGNORE" not in res.error.message


async def test_truncated_structured_output_is_not_repaired() -> None:
    gw, prov = make_gateway()
    prov.push(ChatResponse(text='{"label": "po', finish_reason="length"))
    res = await gw.infer(req(output_schema=SCHEMA))
    assert res.error and "truncated" in res.error.message and len(prov.calls) == 1


async def test_retry_with_backoff_then_success() -> None:
    gw, prov = make_gateway()
    sleeps: list[float] = []

    async def rec(d: float) -> None:
        sleeps.append(d)

    gw.manager._sleep = rec
    prov.push(err(ErrorCode.TIMEOUT), err(ErrorCode.PROVIDER_ERROR), ChatResponse(text="ok"))
    res = await gw.infer(req())
    assert res.status is ResultStatus.SUCCESS and len(res.attempts) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0] * 0.9


async def test_retries_are_bounded() -> None:
    gw, prov = make_gateway(max_retries=1, circuit_failure_threshold=99)
    prov.push(*[err(ErrorCode.PROVIDER_UNAVAILABLE)] * 5)
    res = await gw.infer(req())
    assert res.status is ResultStatus.RETRYABLE_FAILURE and len(prov.calls) == 2


async def test_non_retryable_error_is_not_retried_or_failed_over() -> None:
    profs = [
        profile("a", {C.GENERAL_REASONING}, fallbacks=("b",)),
        profile("b", {C.GENERAL_REASONING}),
    ]
    gw, prov = make_gateway(profiles=profs)
    prov.push(err(ErrorCode.INVALID_REQUEST))
    res = await gw.infer(req())
    assert res.status is ResultStatus.REJECTED and len(prov.calls) == 1


async def test_failover_only_to_explicit_fallback() -> None:
    profs = [
        profile("a", {C.GENERAL_REASONING}, priority=1, fallbacks=("b",)),
        profile("b", {C.GENERAL_REASONING}, priority=2),
        profile("c", {C.GENERAL_REASONING}, priority=3),  # eligible but NOT a listed fallback
    ]
    gw, prov = make_gateway(profiles=profs, max_retries=0)
    prov.push(err(ErrorCode.PROVIDER_UNAVAILABLE), err(ErrorCode.PROVIDER_UNAVAILABLE))
    res = await gw.infer(req())
    assert [c.model for c in prov.calls] == ["a", "b"]  # never "c"
    assert res.status is ResultStatus.RETRYABLE_FAILURE
    prov.push(err(ErrorCode.PROVIDER_UNAVAILABLE), ChatResponse(text="from b"))
    res = await gw.infer(req())
    assert res.status is ResultStatus.SUCCESS and res.model_id == "b"
    assert [a.model_id for a in res.attempts] == ["a", "b"]


async def test_pinned_model_never_fails_over() -> None:
    profs = [
        profile("a", {C.GENERAL_REASONING}, fallbacks=("b",)),
        profile("b", {C.GENERAL_REASONING}),
    ]
    gw, prov = make_gateway(profiles=profs, max_retries=0)
    prov.push(err(ErrorCode.PROVIDER_UNAVAILABLE))
    res = await gw.infer(req(model_id="a"))
    assert res.status is ResultStatus.RETRYABLE_FAILURE and [c.model for c in prov.calls] == ["a"]


async def test_circuit_opens_and_fails_fast() -> None:
    gw, prov = make_gateway(max_retries=0, circuit_failure_threshold=2)
    prov.push(err(ErrorCode.PROVIDER_UNAVAILABLE), err(ErrorCode.PROVIDER_UNAVAILABLE))
    await gw.infer(req())
    await gw.infer(req())
    calls = len(prov.calls)
    res = await gw.infer(req())
    assert len(prov.calls) == calls  # no provider traffic while open
    assert res.status is ResultStatus.REJECTED and res.error.code is ErrorCode.NO_MODEL_AVAILABLE


async def test_validation_failures_do_not_trip_circuit() -> None:
    gw, prov = make_gateway(circuit_failure_threshold=1)
    prov.push(*[ChatResponse(text="bad")] * 4)
    await gw.infer(req(output_schema=SCHEMA))
    await gw.infer(req(output_schema=SCHEMA))
    assert gw.health_monitor.state("m1").value == "closed"


async def test_deadline_stops_work() -> None:
    import asyncio

    class Slow(FakeProvider):
        async def chat(self, params):
            await asyncio.sleep(5)

    gw, _ = make_gateway(provider=Slow())
    res = await gw.infer(req(timeout_seconds=0.05))
    assert res.status is ResultStatus.RETRYABLE_FAILURE and res.error.code is ErrorCode.TIMEOUT


async def test_context_overflow_is_reported_not_truncated() -> None:
    gw, prov = make_gateway(
        profiles=[profile("tiny", {C.GENERAL_REASONING}, context_window=512, max_output_tokens=64)]
    )
    res = await gw.infer(req("x" * 5000))
    assert res.error and res.error.code is ErrorCode.CONTEXT_OVERFLOW and not prov.calls


async def test_embeddings_success_and_no_failover() -> None:
    profs = [
        profile("e1", {C.EMBEDDINGS}, priority=1, fallbacks=("e2",)),
        profile("e2", {C.EMBEDDINGS}, priority=2),
    ]
    gw, prov = make_gateway(profiles=profs, max_retries=0)
    ok = await gw.embed(EmbeddingRequest(texts=["a", "b"]))
    assert ok.status is ResultStatus.SUCCESS and ok.dimensions == 4 and ok.model_id == "e1"
    prov.push(err(ErrorCode.PROVIDER_UNAVAILABLE))
    bad = await gw.embed(EmbeddingRequest(texts=["a"]))
    assert bad.status is ResultStatus.RETRYABLE_FAILURE
    assert [m for m, _ in prov.embed_calls] == ["e1", "e1"]  # never e2


async def test_embedding_dimension_mismatch_rejected() -> None:
    gw, _ = make_gateway(profiles=[profile("e1", {C.EMBEDDINGS}, embedding_dimensions=9)])
    res = await gw.embed(EmbeddingRequest(texts=["a"]))
    assert res.error and res.error.code is ErrorCode.VALIDATION_FAILED


async def test_embeddings_category_rejected_by_infer_and_speech_unsupported() -> None:
    gw, _ = make_gateway()
    r1 = await gw.infer(InferenceRequest.of(ModelCategory.EMBEDDINGS, "x"))
    r2 = await gw.infer(InferenceRequest.of(ModelCategory.SPEECH_RECOGNITION, "x"))
    assert r1.error.code is ErrorCode.INVALID_REQUEST
    assert r2.error.code is ErrorCode.UNSUPPORTED_CAPABILITY


async def test_invalid_schema_rejected_before_provider_call() -> None:
    gw, prov = make_gateway()
    res = await gw.infer(req(output_schema={"type": "not-a-type"}))
    assert res.status is ResultStatus.REJECTED and not prov.calls


async def test_logs_never_contain_prompts_or_secrets(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    gw, prov = make_gateway(max_retries=0)
    secret = "sk-ABCDEF1234567890SECRET"
    prov.push(err(ErrorCode.PROVIDER_ERROR, f"upstream said api_key={secret} Bearer {secret}"))
    res = await gw.infer(req(f"my password is hunter2 {secret}"))
    blob = caplog.text + res.model_dump_json()
    assert secret not in blob and "hunter2" not in blob
