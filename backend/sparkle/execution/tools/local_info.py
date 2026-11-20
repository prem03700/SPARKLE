"""Read-only local information tools: `system.info` and `project.summary`.

`system.info` deliberately omits anything that identifies the person or machine (hostname,
username, addresses, environment variables, paths) to limit fingerprinting and leakage.
"""

from __future__ import annotations

import asyncio
import os
import platform
from collections import Counter
from typing import Any

from sparkle.execution.contracts import (
    Idempotency,
    ResourceLimits,
    SideEffect,
    ToolSpec,
    WorkspaceAccess,
)
from sparkle.execution.registry import ToolContext, ToolRegistry

_MARKERS = (
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "Makefile",
    "README.md",
    "Dockerfile",
    "requirements.txt",
)


def _meminfo() -> tuple[int, int]:
    values: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                if key in ("MemTotal", "MemAvailable"):
                    values[key] = int(rest.split()[0]) // 1024
    except (OSError, ValueError):
        pass
    return values.get("MemTotal", 0), values.get("MemAvailable", 0)


async def system_info(ctx: ToolContext, params: dict[str, Any]) -> dict[str, Any]:
    total, available = _meminfo()
    probe = getattr(ctx.sandbox, "available", None)
    return {
        "os": platform.system(),
        "kernel": platform.release(),
        "architecture": platform.machine(),
        "cpu_count": os.cpu_count() or 0,
        "memory_total_mb": total,
        "memory_available_mb": available,
        "python_version": platform.python_version(),
        "sandbox_available": bool(probe()[0]) if callable(probe) else False,
    }


def _summarise(ws: Any) -> dict[str, Any]:
    by_ext: Counter[str] = Counter()
    files = total = 0
    for parts, size in ws.iter_files():
        files += 1
        total += size
        name = parts[-1]
        by_ext[os.path.splitext(name)[1].lower() or "(none)"] += 1
    top = ws.list_dir("", 200)["entries"]
    names = {e["name"] for e in top}
    return {
        "workspace_id": ws.workspace_id,
        "file_count": files,
        "total_bytes": total,
        "extensions": [{"extension": e, "count": c} for e, c in by_ext.most_common(15)],
        "top_level": [{"name": e["name"], "type": e["type"]} for e in top[:100]],
        "markers": [m for m in _MARKERS if m in names],
    }


async def project_summary(ctx: ToolContext, params: dict[str, Any]) -> dict[str, Any]:
    return await asyncio.to_thread(_summarise, ctx.workspace)


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            tool_id="system.info",
            version="1.0.0",
            description="Report coarse, non-identifying facts about the local machine.",
            input_schema={"type": "object", "additionalProperties": False, "properties": {}},
            output_schema={
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "os",
                    "kernel",
                    "architecture",
                    "cpu_count",
                    "memory_total_mb",
                    "memory_available_mb",
                    "python_version",
                    "sandbox_available",
                ],
                "properties": {
                    "os": {"type": "string"},
                    "kernel": {"type": "string"},
                    "architecture": {"type": "string"},
                    "cpu_count": {"type": "integer"},
                    "memory_total_mb": {"type": "integer"},
                    "memory_available_mb": {"type": "integer"},
                    "python_version": {"type": "string"},
                    "sandbox_available": {"type": "boolean"},
                },
            },
            required_capabilities=["system.read"],
            requires_approval=False,
            limits=ResourceLimits(),
            timeout_seconds=10,
            side_effect=SideEffect.READ,
            idempotency=Idempotency.IDEMPOTENT,
        ),
        system_info,
    )
    registry.register(
        ToolSpec(
            tool_id="project.summary",
            version="1.0.0",
            description="Summarise the structure of the approved workspace (read-only).",
            input_schema={"type": "object", "additionalProperties": False, "properties": {}},
            output_schema={
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "workspace_id",
                    "file_count",
                    "total_bytes",
                    "extensions",
                    "top_level",
                    "markers",
                ],
                "properties": {
                    "workspace_id": {"type": "string"},
                    "file_count": {"type": "integer"},
                    "total_bytes": {"type": "integer"},
                    "extensions": {"type": "array", "items": {"type": "object"}},
                    "top_level": {"type": "array", "items": {"type": "object"}},
                    "markers": {"type": "array", "items": {"type": "string"}},
                },
            },
            required_capabilities=["project.read"],
            requires_approval=False,
            limits=ResourceLimits(),
            timeout_seconds=30,
            side_effect=SideEffect.READ,
            idempotency=Idempotency.IDEMPOTENT,
            workspace_access=WorkspaceAccess.READ,
            requires_workspace=True,
        ),
        project_summary,
    )
