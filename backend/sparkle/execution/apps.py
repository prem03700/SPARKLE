"""Application integration framework.

A host application is integrated through a *manifest* approved at the composition root (never by a
model). The manifest pins an absolute executable and declares each action as a fixed argv
template plus a typed parameter schema. The model supplies only schema-validated parameter
*values*; it can never choose the program, add flags, or introduce a shell.

Safety rules enforced at registration (fail closed):
* executable is an absolute, existing, executable regular file not writable by group/other;
* shells, interpreters and "run-anything" launchers are refused (they are arbitrary execution);
* every `{placeholder}` maps to a declared parameter; string parameters must be bounded by
  `enum` or `pattern` and `maxLength`;
* all app actions require explicit approval (they leave the sandbox: SideEffect.EXTERNAL or more).

Applications run on the host (they cannot be sandboxed generically), so they get an empty
environment (plus an explicit allow-list), no stdin, an own session, the process-tree memory/count
monitor, a timeout and cancellation. Browser automation and device integrations are *not*
implemented; they would be additional manifests/adapters behind this same framework.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator

from sparkle.execution.contracts import (
    Idempotency,
    ResourceLimits,
    SideEffect,
    StrictModel,
    ToolSpec,
)
from sparkle.execution.errors import ToolFailure, ValidationFailed
from sparkle.execution.registry import ToolContext, ToolRegistry

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_ALLOWED_ENV = frozenset(
    {"DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "LANG", "LC_ALL"}
)
_REFUSED_PROGRAMS = (
    "sh",
    "bash",
    "dash",
    "zsh",
    "fish",
    "csh",
    "tcsh",
    "ksh",
    "ash",
    "busybox",
    "env",
    "sudo",
    "su",
    "doas",
    "pkexec",
    "xargs",
    "find",
    "nohup",
    "nice",
    "timeout",
    "strace",
    "ltrace",
    "gdb",
    "ssh",
    "scp",
    "nc",
    "ncat",
    "netcat",
    "socat",
    "curl",
    "wget",
    "bwrap",
    "docker",
    "podman",
    "perl",
    "ruby",
    "node",
    "nodejs",
    "php",
    "lua",
    "awk",
    "gawk",
    "mawk",
    "tclsh",
    "osascript",
    "powershell",
    "pwsh",
    "cmd",
    "xdg-open",
    "open",
)
_REFUSED_PREFIXES = ("python", "pypy", "perl", "ruby", "node", "php", "lua")


class AppAction(StrictModel):
    name: str
    description: str = Field(min_length=10, max_length=500)
    argv: list[str] = Field(max_length=32)  # arguments after the executable
    properties: dict[str, dict[str, Any]] = Field(default_factory=dict)
    required: list[str] = Field(default_factory=list)
    side_effect: SideEffect = SideEffect.EXTERNAL
    idempotency: Idempotency = Idempotency.NON_IDEMPOTENT
    timeout_seconds: float = Field(default=30, gt=0, le=300)

    @field_validator("name")
    @classmethod
    def _name_ok(cls, value: str) -> str:
        if not _NAME.match(value):
            raise ValueError("action name must match [a-z][a-z0-9_]{1,31}")
        return value


class AppManifest(StrictModel):
    app_id: str
    executable: str
    actions: list[AppAction] = Field(min_length=1, max_length=32)
    env_passthrough: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("app_id")
    @classmethod
    def _app_ok(cls, value: str) -> str:
        if not _NAME.match(value):
            raise ValueError("app_id must match [a-z][a-z0-9_]{1,31}")
        return value


def _vet_executable(path: str) -> tuple[str, str]:
    """Return (approved_path, resolved_real_path). The approved path is what gets executed
    (multicall binaries dispatch on argv[0]); the resolved path is re-checked on every run."""
    candidate = Path(path)
    if not candidate.is_absolute():
        raise ValidationFailed("application executable must be an absolute path")
    real = candidate.resolve(strict=True)
    info = real.stat()
    if not stat.S_ISREG(info.st_mode) or not os.access(real, os.X_OK):
        raise ValidationFailed("application executable must be an executable regular file")
    if info.st_mode & 0o022:
        raise ValidationFailed("application executable must not be group/world writable")
    for name in {candidate.name.lower(), real.name.lower()}:
        if name in _REFUSED_PROGRAMS or name.startswith(_REFUSED_PREFIXES):
            raise ValidationFailed(
                "shells, interpreters and generic launchers cannot be integrated"
            )
    return str(candidate), str(real)


def _vet_action(action: AppAction) -> None:
    declared = set(action.properties)
    used: set[str] = set()
    for element in action.argv:
        found = set(_PLACEHOLDER.findall(element))
        if "{" in _PLACEHOLDER.sub("", element) or "}" in _PLACEHOLDER.sub("", element):
            raise ValidationFailed("argv contains a malformed placeholder")
        used |= found
    if used - declared:
        raise ValidationFailed("argv references an undeclared parameter")
    if not set(action.required) <= declared:
        raise ValidationFailed("required lists an undeclared parameter")
    for schema in action.properties.values():
        kind = schema.get("type")
        if kind not in ("string", "integer", "number", "boolean"):
            raise ValidationFailed("parameters must be string, integer, number or boolean")
        if kind == "string" and not (
            "enum" in schema or ("pattern" in schema and "maxLength" in schema)
        ):
            raise ValidationFailed("string parameters need an enum, or a pattern and maxLength")


def _render(action: AppAction, params: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for element in action.argv:
        whole = _PLACEHOLDER.fullmatch(element)

        def sub(match: re.Match[str]) -> str:
            value = params.get(match.group(1))
            if value is None:
                raise ToolFailure("missing parameter value", code="MISSING_PARAMETER")
            text = str(value).lower() if isinstance(value, bool) else str(value)
            if "\x00" in text:
                raise ValidationFailed("parameter contains a NUL byte")
            return text

        rendered = _PLACEHOLDER.sub(sub, element)
        if whole and rendered.startswith("-"):
            raise ValidationFailed("parameter values may not look like command-line options")
        out.append(rendered)
    return out


def register_application(registry: ToolRegistry, manifest: AppManifest) -> list[str]:
    """Vet the manifest and register one approval-gated tool per action. Returns tool ids."""
    executable, resolved = _vet_executable(manifest.executable)
    passthrough = [n for n in manifest.env_passthrough if n in _ALLOWED_ENV]
    if len(passthrough) != len(manifest.env_passthrough):
        raise ValidationFailed("environment variable is not on the pass-through allow-list")
    tool_ids: list[str] = []
    for action in manifest.actions:
        _vet_action(action)
        tool_id = f"app.{manifest.app_id}.{action.name}"

        def make(act: AppAction):  # bind per-action
            async def handler(ctx: ToolContext, params: dict[str, Any]) -> dict[str, Any]:
                if os.path.realpath(executable) != resolved:
                    raise ToolFailure(
                        "approved executable changed on disk", code="EXECUTABLE_CHANGED"
                    )
                argv = [executable, *_render(act, params)]
                env = {"PATH": "/usr/bin:/bin"}
                env.update({k: os.environ[k] for k in passthrough if k in os.environ})
                limits = ctx.spec.limits
                outcome = await ctx.processes.run(
                    ctx.execution_id,
                    argv,
                    env=env,
                    timeout_seconds=ctx.spec.timeout_seconds,
                    max_output_bytes=limits.max_output_bytes,
                    max_memory_bytes=limits.max_memory_mb * 1024 * 1024,
                    max_processes=limits.max_processes,
                )
                return {
                    "exit_code": outcome.returncode,
                    "stdout": outcome.stdout.decode("utf-8", "replace"),
                    "stderr": outcome.stderr.decode("utf-8", "replace"),
                    "truncated": outcome.truncated,
                    "killed_reason": outcome.reason,
                    "duration_ms": outcome.duration_ms,
                }

            return handler

        registry.register(
            ToolSpec(
                tool_id=tool_id,
                version="1.0.0",
                description=action.description,
                input_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "properties": action.properties,
                    "required": action.required,
                },
                output_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "exit_code",
                        "stdout",
                        "stderr",
                        "truncated",
                        "killed_reason",
                        "duration_ms",
                    ],
                    "properties": {
                        "exit_code": {"type": ["integer", "null"]},
                        "stdout": {"type": "string"},
                        "stderr": {"type": "string"},
                        "truncated": {"type": "boolean"},
                        "killed_reason": {"type": ["string", "null"]},
                        "duration_ms": {"type": "integer"},
                    },
                },
                required_capabilities=[f"app.{manifest.app_id}"],
                requires_approval=True,
                limits=ResourceLimits(max_processes=16),
                timeout_seconds=action.timeout_seconds,
                side_effect=action.side_effect,
                idempotency=action.idempotency,
            ),
            make(action),
        )
        tool_ids.append(tool_id)
    return tool_ids
