"""Tool registry: the single, default-deny catalogue of things the engine may run.

A tool that is not registered (or has been disabled) cannot be invoked, whatever an agent asks for.
Registration validates the full ToolSpec; invocation validates inputs and outputs against the
spec's JSON Schemas. Validation errors report schema paths and keywords only - never values -
because values may be secrets.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from threading import RLock
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator

from sparkle.execution.contracts import ActorRef, ToolSpec
from sparkle.execution.errors import OutputInvalid, UnknownTool, ValidationFailed
from sparkle.execution.process_manager import ProcessManager
from sparkle.execution.sandbox import Sandbox
from sparkle.execution.workspace import Workspace


@dataclass(frozen=True)
class ToolContext:
    """Least-privilege handle given to a handler. It holds only what the ToolSpec declared."""

    execution_id: UUID
    actor: ActorRef
    spec: ToolSpec
    workspace: Workspace | None
    sandbox: Sandbox
    processes: ProcessManager


Handler = Callable[[ToolContext, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class RegisteredTool:
    spec: ToolSpec
    handler: Handler
    input_validator: Draft202012Validator
    output_validator: Draft202012Validator


def _summarise(validator: Draft202012Validator, value: Any) -> str:
    problems = []
    for error in sorted(
        validator.iter_errors(value), key=lambda e: list(map(str, e.absolute_path))
    ):
        where = "/".join(str(p) for p in error.absolute_path) or "(root)"
        problems.append(f"{where}: {error.validator}")
        if len(problems) == 5:
            break
    return "; ".join(problems)


class ToolRegistry:
    def __init__(self) -> None:
        self._lock = RLock()
        self._tools: dict[str, RegisteredTool] = {}
        self._disabled: set[str] = set()

    def register(self, spec: ToolSpec, handler: Handler, *, replace: bool = False) -> None:
        with self._lock:
            if spec.tool_id in self._tools and not replace:
                raise ValueError(f"tool already registered: {spec.tool_id}")
            self._tools[spec.tool_id] = RegisteredTool(
                spec,
                handler,
                Draft202012Validator(spec.input_schema),
                Draft202012Validator(spec.output_schema),
            )

    def disable(self, tool_id: str) -> None:
        """Operator kill-switch: the tool stays registered but cannot run."""
        with self._lock:
            self._disabled.add(tool_id)

    def enable(self, tool_id: str) -> None:
        with self._lock:
            self._disabled.discard(tool_id)

    def get(self, tool_id: str) -> RegisteredTool:
        with self._lock:
            tool = self._tools.get(tool_id)
            if tool is None or tool_id in self._disabled:
                raise UnknownTool("no such tool is available")
            return tool

    def specs(self) -> list[ToolSpec]:
        with self._lock:
            return [t.spec for tid, t in sorted(self._tools.items()) if tid not in self._disabled]

    # ------------------------------------------------------------------ validation
    @staticmethod
    def validate_input(tool: RegisteredTool, params: dict[str, Any]) -> None:
        if not tool.input_validator.is_valid(params):
            raise ValidationFailed(
                "input does not match the tool schema: " + _summarise(tool.input_validator, params)
            )

    @staticmethod
    def validate_output(tool: RegisteredTool, data: Any) -> None:
        if not isinstance(data, dict) or not tool.output_validator.is_valid(data):
            raise OutputInvalid(
                "tool output failed validation: "
                + (
                    _summarise(tool.output_validator, data)
                    if isinstance(data, dict)
                    else "not an object"
                )
            )
