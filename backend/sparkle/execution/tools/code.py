"""`code.run_python`: run Python in the sandbox and return a *validated* result.

The tool has no side effects on the host: the program runs in an isolated namespace whose only
writable area is a throw-away tmpfs. If the caller supplies `expect_json` / `result_schema`, stdout
must parse as strict JSON and satisfy the schema, otherwise the tool fails instead of returning
unvalidated data.
"""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator

from sparkle.execution.contracts import (
    Idempotency,
    ResourceLimits,
    SideEffect,
    ToolSpec,
    WorkspaceAccess,
    check_schema_safe,
)
from sparkle.execution.errors import ToolFailure, ValidationFailed
from sparkle.execution.registry import ToolContext, ToolRegistry
from sparkle.execution.sandbox import SandboxRequest

MAX_RESULT_SCHEMA_BYTES = 20_000

_INPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["code"],
    "properties": {
        "code": {"type": "string", "minLength": 1, "maxLength": 200_000},
        "stdin": {"type": "string", "maxLength": 100_000},
        "timeout_seconds": {"type": "number", "minimum": 0.5, "maximum": 60},
        "include_workspace": {"type": "boolean"},
        "expect_json": {"type": "boolean"},
        "result_schema": {"type": "object"},
    },
}
_OUTPUT = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "exit_code",
        "stdout",
        "stderr",
        "truncated",
        "timed_out",
        "killed_reason",
        "duration_ms",
        "peak_memory_mb",
        "peak_processes",
    ],
    "properties": {
        "exit_code": {"type": ["integer", "null"]},
        "stdout": {"type": "string"},
        "stderr": {"type": "string"},
        "truncated": {"type": "boolean"},
        "timed_out": {"type": "boolean"},
        "killed_reason": {"type": ["string", "null"]},
        "duration_ms": {"type": "integer"},
        "peak_memory_mb": {"type": "number"},
        "peak_processes": {"type": "integer"},
        "result": {},
    },
}


def _reject_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant {token}")


async def run_python(ctx: ToolContext, params: dict[str, Any]) -> dict[str, Any]:
    schema = params.get("result_schema")
    validator: Draft202012Validator | None = None
    if schema is not None:
        try:
            if len(json.dumps(schema)) > MAX_RESULT_SCHEMA_BYTES:
                raise ValueError("schema too large")
            check_schema_safe(schema)
        except Exception:  # noqa: BLE001 - any schema problem is a caller error
            raise ValidationFailed("result_schema is not an acceptable JSON Schema") from None
        validator = Draft202012Validator(schema)
    expect_json = params.get("expect_json", False) or validator is not None

    workspace = None
    if params.get("include_workspace"):
        if ctx.workspace is None:
            raise ToolFailure("a workspace is required to include it", code="WORKSPACE_REQUIRED")
        workspace = ctx.workspace

    result = await ctx.sandbox.run_python(
        ctx.execution_id,
        SandboxRequest(
            code=params["code"],
            stdin=params.get("stdin"),
            timeout_seconds=min(params.get("timeout_seconds", 10.0), ctx.spec.timeout_seconds - 5),
            limits=ctx.spec.limits,
            workspace=workspace,  # type: ignore[arg-type]
        ),
    )
    out: dict[str, Any] = {
        "exit_code": result.exit_code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "truncated": result.truncated,
        "timed_out": result.timed_out,
        "killed_reason": result.killed_reason,
        "duration_ms": result.duration_ms,
        "peak_memory_mb": result.peak_memory_mb,
        "peak_processes": result.peak_processes,
    }
    if expect_json:
        if result.exit_code != 0 or result.truncated or result.killed_reason:
            raise ToolFailure(
                "program did not finish cleanly, so its result cannot be validated",
                code="RESULT_VALIDATION_FAILED",
            )
        try:
            parsed = json.loads(result.stdout, parse_constant=_reject_constant)
        except ValueError:
            raise ToolFailure(
                "program output is not strict JSON", code="RESULT_VALIDATION_FAILED"
            ) from None
        if validator is not None and not validator.is_valid(parsed):
            problems = sorted(
                {
                    f"{'/'.join(map(str, e.absolute_path)) or '(root)'}: {e.validator}"
                    for e in validator.iter_errors(parsed)
                }
            )[:5]
            raise ToolFailure(
                "program output does not match result_schema: " + "; ".join(problems),
                code="RESULT_VALIDATION_FAILED",
            )
        out["result"] = parsed
    return out


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            tool_id="code.run_python",
            version="1.0.0",
            description="Run Python 3 in an isolated sandbox (no network, no host files).",
            input_schema=_INPUT,
            output_schema=_OUTPUT,
            required_capabilities=["code.execute"],
            requires_approval=False,
            limits=ResourceLimits(),
            timeout_seconds=75,
            side_effect=SideEffect.NONE,
            idempotency=Idempotency.IDEMPOTENT,
            workspace_access=WorkspaceAccess.READ,
            requires_workspace=False,
        ),
        run_python,
    )
