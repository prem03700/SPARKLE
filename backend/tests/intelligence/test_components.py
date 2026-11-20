from __future__ import annotations

import pytest

from sparkle.intelligence.context import ContextManager, ContextOverflowError, ContextPolicy
from sparkle.intelligence.contracts import (
    ErrorCode,
    InferenceRequest,
    Locality,
    Message,
    Role,
)
from sparkle.intelligence.health import CircuitState, ModelHealthMonitor
from sparkle.intelligence.providers.base import DiscoveredModel
from sparkle.intelligence.registry import ModelRegistry
from sparkle.intelligence.router import ModelRouter, RouteQuery
from sparkle.intelligence.settings import ConfigError, IntelligenceSettings, default_profiles
from sparkle.intelligence.validator import InvalidSchemaError, ResponseValidator, check_schema

from .conftest import C, FakeProvider, make_gateway, profile


def _router(profiles, provider=None, allow_remote=False):
    reg = ModelRegistry()
    for p in profiles:
        reg.register(p)
    prov = provider or FakeProvider()
    health = ModelHealthMonitor()
    return reg, health, ModelRouter(reg, health, {prov.name: prov}, allow_remote)


# ---- registry -------------------------------------------------------------------------
def test_multiple_local_models_register_and_list_by_category() -> None:
    reg, _, _ = _router(
        [
            profile("a", {C.CODING}),
            profile("b", {C.CODING, C.PLANNING}),
            profile("e", {C.EMBEDDINGS}),
        ]
    )
    assert [p.id for p in reg.list(C.CODING)] == ["a", "b"]
    assert [p.id for p in reg.list(C.EMBEDDINGS)] == ["e"]
    with pytest.raises(ValueError):
        reg.register(profile("a", {C.CODING}))


def test_discovery_marks_availability_and_clamps_context() -> None:
    reg, _, _ = _router([profile("a", {C.CODING}, provider_model="x", context_window=8192)])
    assert reg.is_available("a") is None
    reg.apply_discovery("ollama", [DiscoveredModel(name="x:latest", context_length=2048)])
    assert reg.is_available("a") is True and reg.effective_context("a") == 2048
    reg.apply_discovery("ollama", [])
    assert reg.is_available("a") is False


def test_profile_validation() -> None:
    with pytest.raises(ValueError):
        profile("a", {C.CODING}, fallbacks=("a",))
    with pytest.raises(ValueError):
        profile("a", {C.VISION})  # vision needs supports_vision
    with pytest.raises(ValueError):
        profile("a", {C.CODING}, context_window=1024, max_output_tokens=1024)
    with pytest.raises(ValueError):
        profile("Bad Id!", {C.CODING})


def test_unknown_fallback_fails_closed() -> None:
    with pytest.raises(ConfigError):
        make_gateway(profiles=[profile("a", {C.CODING}, fallbacks=("ghost",))])


def test_default_profiles_cover_installed_models() -> None:
    gw, _ = make_gateway(profiles=default_profiles())
    cats = {c for p in gw.registry.list() for c in p.categories}
    assert {
        C.GENERAL_REASONING,
        C.CODING,
        C.RESEARCH,
        C.PLANNING,
        C.CLASSIFICATION,
        C.EMBEDDINGS,
    } <= cats
    assert C.VISION not in cats  # honest: no vision/speech model configured by default


# ---- router ---------------------------------------------------------------------------
def test_router_prefers_priority_and_skips_unavailable_and_circuit_open() -> None:
    reg, health, router = _router(
        [profile("a", {C.CODING}, priority=1), profile("b", {C.CODING}, priority=2)]
    )
    assert router.route(RouteQuery(C.CODING)).candidates[0].id == "a"
    reg.apply_discovery("ollama", [DiscoveredModel(name="b:latest")])  # a missing
    d = router.route(RouteQuery(C.CODING))
    assert [p.id for p in d.candidates] == ["b"] and d.rejected["a"] == "model not available"
    for _ in range(3):
        health.record_failure("b", ErrorCode.PROVIDER_UNAVAILABLE)
    d = router.route(RouteQuery(C.CODING))
    assert not d.candidates and d.rejected["b"] == "circuit open"


def test_router_remote_provider_requires_policy_and_request_opt_in() -> None:
    remote = FakeProvider(locality=Locality.REMOTE)
    p = [profile("r", {C.CODING})]
    _, _, deny_all = _router(p, remote, allow_remote=False)
    assert not deny_all.route(RouteQuery(C.CODING, allow_remote=True)).candidates
    _, _, policy_only = _router(p, remote, allow_remote=True)
    assert not policy_only.route(RouteQuery(C.CODING, allow_remote=False)).candidates
    d = policy_only.route(RouteQuery(C.CODING, allow_remote=True))
    assert [x.id for x in d.candidates] == ["r"]


def test_router_pinned_category_mismatch_denied() -> None:
    _, _, router = _router([profile("a", {C.CODING})])
    d = router.route(RouteQuery(C.PLANNING, model_id="a"))
    assert not d.candidates and d.error_code is ErrorCode.POLICY_DENIED


def test_router_vision_requires_support() -> None:
    _, _, router = _router(
        [profile("v", {C.VISION}, supports_vision=True), profile("t", {C.GENERAL_REASONING})]
    )
    assert router.route(RouteQuery(C.VISION, needs_vision=True)).candidates[0].id == "v"
    assert not router.route(RouteQuery(C.GENERAL_REASONING, needs_vision=True)).candidates


def test_gateway_refuses_remote_provider_by_default() -> None:
    with pytest.raises(ConfigError):
        make_gateway(provider=FakeProvider(locality=Locality.REMOTE))
    gw = make_gateway(provider=FakeProvider(locality=Locality.REMOTE), allow_remote_providers=True)
    assert gw is not None


# ---- health ---------------------------------------------------------------------------
def test_circuit_breaker_transitions() -> None:
    now = [0.0]
    h = ModelHealthMonitor(failure_threshold=2, cooldown_seconds=10, clock=lambda: now[0])
    h.record_failure("m", ErrorCode.TIMEOUT)
    assert h.state("m") is CircuitState.CLOSED
    h.record_failure("m", ErrorCode.TIMEOUT)
    assert h.state("m") is CircuitState.OPEN and not h.allow("m")
    now[0] = 11
    assert h.state("m") is CircuitState.HALF_OPEN
    assert h.allow("m") and not h.allow("m")  # exactly one probe
    h.record_failure("m", ErrorCode.TIMEOUT)  # failed probe re-opens
    assert h.state("m") is CircuitState.OPEN
    now[0] = 30
    assert h.allow("m")
    h.record_success("m", 5.0)
    assert h.state("m") is CircuitState.CLOSED


# ---- context --------------------------------------------------------------------------
def _msgs(n: int, size: int = 300) -> list[Message]:
    sys = Message(role=Role.SYSTEM, content="rules")
    return [sys] + [Message(role=Role.USER, content="u" * size) for _ in range(n)]


def test_context_fits_without_change() -> None:
    out, rep = ContextManager().fit(_msgs(2), 4096, 512)
    assert len(out) == 3 and not rep.truncated


def test_context_error_policy_raises() -> None:
    with pytest.raises(ContextOverflowError):
        ContextManager().fit(_msgs(40), 1024, 256)


def test_context_truncate_oldest_keeps_system_and_last_and_reports() -> None:
    msgs = _msgs(40)
    out, rep = ContextManager().fit(msgs, 2048, 256, ContextPolicy.TRUNCATE_OLDEST)
    assert rep.truncated and rep.dropped_messages > 0
    assert out[0].role is Role.SYSTEM and out[-1] is msgs[-1]


def test_context_never_cuts_final_message() -> None:
    msgs = [Message(role=Role.SYSTEM, content="s"), Message(role=Role.USER, content="x" * 20000)]
    with pytest.raises(ContextOverflowError):
        ContextManager().fit(msgs, 1024, 256, ContextPolicy.TRUNCATE_OLDEST)


# ---- validator ------------------------------------------------------------------------
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


def test_validator_accepts_plain_and_fenced_json() -> None:
    v = ResponseValidator()
    assert v.validate('{"n": 1}', SCHEMA).data == {"n": 1}
    assert v.validate('```json\n{"n": 2}\n```', SCHEMA).data == {"n": 2}


@pytest.mark.parametrize(
    "text",
    ['{"n": "x"}', 'Sure! Here: {"n": 1}', '{"n": NaN}', "{", '{"m": 1}', "[" * 100000],
)
def test_validator_rejects_bad_output_without_echoing_content(text: str) -> None:
    out = ResponseValidator().validate(text, SCHEMA)
    assert not out.ok and out.errors
    assert "Sure" not in " ".join(out.errors)


def test_validator_size_limit_and_no_schema() -> None:
    v = ResponseValidator()
    assert not v.validate("x" * 100, None, max_bytes=10).ok
    assert v.validate("anything", None).ok


def test_schema_checks_fail_closed() -> None:
    with pytest.raises(InvalidSchemaError):
        check_schema({"type": "nope"})
    with pytest.raises(InvalidSchemaError):
        check_schema({"$ref": "https://evil.example/schema.json"})
    check_schema({"$defs": {"a": {"type": "string"}}, "$ref": "#/$defs/a"})


# ---- contracts / security -------------------------------------------------------------
def test_request_rejects_tools_and_unknown_fields() -> None:
    with pytest.raises(ValueError):
        InferenceRequest.model_validate(
            {"category": "coding", "messages": [{"role": "user", "content": "x"}], "tools": []}
        )


def test_result_and_params_have_no_tool_execution_surface() -> None:
    from dataclasses import fields

    from sparkle.intelligence.contracts import InferenceResult
    from sparkle.intelligence.providers.base import ChatParams

    banned = {"tools", "tool_calls", "functions", "execute", "command"}
    assert not banned & set(InferenceResult.model_fields)
    assert not banned & {f.name for f in fields(ChatParams)}


def test_unsupported_contract_major_version_rejected() -> None:
    with pytest.raises(ValueError):
        InferenceRequest.of(C.CODING, "x", contract_version="2.0.0")


def test_settings_default_is_local_only() -> None:
    s = IntelligenceSettings(_env_file=None)
    assert s.allow_remote_providers is False and "127.0.0.1" in s.ollama_base_url
