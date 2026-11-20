from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from sparkle.intelligence.contracts import ResultStatus
from sparkle.intelligence.evaluation import DEFAULT_SUITE, benchmark_embeddings, evaluate_model
from sparkle.intelligence.providers.base import ChatResponse, DiscoveredModel
from sparkle.main import app

from .conftest import C, make_gateway, profile


def test_models_and_health_endpoints_use_gateway_without_leaking_internals() -> None:
    gw, prov = make_gateway(profiles=[profile("m1", {C.CODING}, provider_model="x")])
    prov.models = [DiscoveredModel(name="x:latest")]
    app.state.intelligence = gw
    try:
        client = TestClient(app)
        origin = "http://127.0.0.1:5173"
        token = client.get("/api/v1/session", headers={"Origin": origin}).json()["access_token"]
        auth = {"Origin": origin, "Authorization": f"Bearer {token}"}
        r = client.get("/api/v1/intelligence/models", params={"category": "coding"}, headers=auth)
        assert r.status_code == 200
        body = r.json()
        assert (
            body[0]["id"] == "m1"
            and body[0]["available"] is True
            and body[0]["locality"] == "local"
        )
        h = client.get("/api/v1/intelligence/health", headers=auth).json()
        assert h["providers"]["ollama"]["ok"] is True and "m1" in h["models"]
        assert (
            client.get("/api/v1/intelligence/models", params={"category": "bogus"}, headers=auth).status_code
            == 422
        )
        # No HTTP inference surface in this release; pass the local browser boundary first.
        assert (
            client.post(
                "/api/v1/intelligence/infer",
                json={},
                headers={"Origin": origin, "Authorization": f"Bearer {token}"},
            ).status_code
            == 404
        )
    finally:
        del app.state.intelligence


@pytest.mark.anyio
async def test_evaluator_scores_cases_and_reports_latency() -> None:
    gw, prov = make_gateway(profiles=[profile("fast", {C.CLASSIFICATION}, max_output_tokens=512)])
    prov.push(
        *[
            ChatResponse(
                text='{"label": "positive"}', completion_tokens=10, eval_ms=100.0, prompt_tokens=5
            )
        ]
        * 3
    )
    report = await evaluate_model(gw, "fast", DEFAULT_SUITE, repeats=2)
    summary = report.summary()
    assert [c.case_id for c in report.cases] == ["classify_sentiment"]  # category-filtered
    assert summary["pass_rate"] == 1.0 and summary["tokens_per_s_mean"] == 100.0
    assert summary["latency_p50_ms"] is not None and summary["cold_start_ms"] is not None


@pytest.mark.anyio
async def test_evaluator_counts_failures() -> None:
    gw, prov = make_gateway(profiles=[profile("fast", {C.CLASSIFICATION})])
    prov.push(*[ChatResponse(text="garbage")] * 12)
    report = await evaluate_model(gw, "fast", DEFAULT_SUITE, repeats=1)
    assert report.summary()["pass_rate"] == 0.0
    assert report.cases[0].errors["validation_failed"] == 1


@pytest.mark.anyio
async def test_embedding_benchmark_shape() -> None:
    gw, _ = make_gateway(profiles=[profile("e", {C.EMBEDDINGS})])
    out = await benchmark_embeddings(gw, "e", batch=4, repeats=2)
    assert out["dimensions"] == 4 and out["texts_per_s"] > 0
    assert ResultStatus.SUCCESS.value == "success"
