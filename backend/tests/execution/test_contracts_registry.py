"""Tool contract completeness, registry default-deny and digest binding."""

import pytest
from pydantic import ValidationError

from sparkle.execution.contracts import (
    ActionProposal,
    ActorRef,
    Idempotency,
    NetworkPolicy,
    SideEffect,
    ToolSpec,
    canonical_json,
)
from sparkle.execution.errors import UnknownTool, ValidationFailed
from sparkle.execution.registry import ToolRegistry
from sparkle.execution.tools import register_default_tools

OBJ = {"type": "object", "additionalProperties": False, "properties": {}}


def spec(**over):
    base = dict(
        tool_id="demo.tool", version="1.0.0", description="A demonstration tool for tests.",
        input_schema=OBJ, output_schema={"type": "object"}, required_capabilities=["demo.use"],
        requires_approval=False, timeout_seconds=5, side_effect=SideEffect.READ,
        idempotency=Idempotency.IDEMPOTENT,
    )
    base.update(over)
    return ToolSpec(**base)


def test_every_builtin_tool_declares_all_twelve_required_fields():
    registry = ToolRegistry()
    register_default_tools(registry)
    assert len(registry.specs()) >= 10
    for s in registry.specs():
        assert s.tool_id and s.version and len(s.description) >= 10
        assert s.input_schema["type"] == "object" and s.input_schema["additionalProperties"] is False
        assert s.output_schema["type"] == "object"
        assert s.required_capabilities
        assert isinstance(s.requires_approval, bool) and s.allowed_actor_kinds
        assert s.limits.max_memory_mb > 0 and s.limits.max_output_bytes > 0
        assert s.timeout_seconds > 0
        assert s.network is NetworkPolicy.NONE
        assert isinstance(s.side_effect, SideEffect) and isinstance(s.idempotency, Idempotency)


def test_destructive_and_external_tools_must_require_approval():
    for effect in (SideEffect.DESTRUCTIVE, SideEffect.EXTERNAL):
        with pytest.raises(ValidationError):
            spec(side_effect=effect, requires_approval=False)
        assert spec(side_effect=effect, requires_approval=True)


@pytest.mark.parametrize("bad", [
    dict(tool_id="NoCategory"), dict(tool_id="a.B"), dict(version="1.0"),
    dict(required_capabilities=[]), dict(required_capabilities=["bad cap"]),
    dict(input_schema={"type": "object"}),  # open schema: additionalProperties not false
    dict(input_schema={"type": "array"}),
    dict(output_schema={"type": "object", "properties": {"x": {"$ref": "http://evil/x"}}}),
    dict(timeout_seconds=0), dict(description="short"),
])
def test_invalid_specs_are_refused(bad):
    with pytest.raises(ValidationError):
        spec(**bad)


def test_network_access_cannot_be_declared():
    with pytest.raises(ValidationError):
        spec(network="allowlist")


def test_registry_is_default_deny_and_supports_kill_switch():
    registry = ToolRegistry()
    with pytest.raises(UnknownTool):
        registry.get("shell.exec")

    async def handler(ctx, params):
        return {}

    registry.register(spec(), handler)
    assert registry.get("demo.tool")
    with pytest.raises(ValueError):
        registry.register(spec(), handler)  # no silent overwrite
    registry.disable("demo.tool")
    with pytest.raises(UnknownTool):
        registry.get("demo.tool")
    assert registry.specs() == []
    registry.enable("demo.tool")
    assert registry.get("demo.tool")


def test_validation_errors_never_echo_values():
    registry = ToolRegistry()
    register_default_tools(registry)
    tool = registry.get("fs.write_file")
    with pytest.raises(ValidationFailed) as err:
        registry.validate_input(tool, {"path": 12345, "content": "TOPSECRET-VALUE", "bogus": "S3CRET"})
    assert "TOPSECRET" not in err.value.message and "S3CRET" not in err.value.message
    assert "12345" not in err.value.message


def _proposal(**over):
    base = dict(actor=ActorRef(kind="agent", id="coding"), action_type="test", adapter="fs.delete",
                parameters={"path": "a.txt"}, idempotency_key="key-00000001", workspace_id="w1")
    base.update(over)
    return ActionProposal(**base)


def test_digest_is_stable_order_independent_and_content_bound():
    a = _proposal(parameters={"x": 1, "y": [1, 2]})
    b = _proposal(parameters={"y": [1, 2], "x": 1})
    assert a.digest_for("1.0.0") == b.digest_for("1.0.0")
    assert a.digest_for("1.0.0") != a.digest_for("1.0.1")          # tool version bound
    assert a.digest_for("1.0.0") != _proposal(parameters={"x": 2, "y": [1, 2]}).digest_for("1.0.0")
    assert a.digest_for("1.0.0") != _proposal(workspace_id="w2", parameters=a.parameters).digest_for("1.0.0")
    assert a.digest_for("1.0.0") != _proposal(actor=ActorRef(kind="agent", id="evil"),
                                              parameters=a.parameters).digest_for("1.0.0")
    # envelope-only differences do not change the digest
    c = _proposal(parameters=a.parameters, rationale_summary="different words")
    assert a.digest_for("1.0.0") == c.digest_for("1.0.0")


def test_non_finite_numbers_cannot_enter_a_digest():
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})


def test_unsupported_contract_major_is_rejected():
    with pytest.raises(ValidationError):
        _proposal(contract_version="2.0.0")
