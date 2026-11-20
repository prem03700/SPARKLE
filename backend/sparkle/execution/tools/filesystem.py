"""Filesystem adapter: seven workspace-confined tools.

All paths are relative to an *approved* workspace; the engine hands the handler only that
workspace (read-only for read tools). Blocking I/O runs in a worker thread.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from sparkle.execution.contracts import (
    Idempotency,
    ResourceLimits,
    SideEffect,
    ToolSpec,
    WorkspaceAccess,
)
from sparkle.execution.registry import Handler, ToolContext, ToolRegistry
from sparkle.execution.workspace import Workspace

_PATH = {"type": "string", "minLength": 1, "maxLength": 1024}
_SHA = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
_MAX_FILE = 5_242_880


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


def _wrap(fn: Callable[[Workspace, dict[str, Any]], dict[str, Any]]) -> Handler:
    async def handler(ctx: ToolContext, params: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(fn, ctx.workspace, params)  # type: ignore[arg-type]

    return handler


def _norm(ws: Workspace, rel: str) -> str:
    return "/".join(ws.parts(rel, allow_root=True)) or "."


# ----------------------------------------------------------------------------- handlers
def _read(ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    out = ws.read_text(p["path"], p.get("max_bytes", 262_144))
    return {"path": _norm(ws, p["path"]), **out}


def _list(ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    out = ws.list_dir(p.get("path", ""), p.get("max_entries"))
    return {"path": _norm(ws, p.get("path", "")), **out}


def _write(ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    out = ws.write_text(
        p["path"],
        p["content"],
        overwrite=p.get("overwrite", True),
        create_parents=p.get("create_parents", True),
        expected_sha256=p.get("expected_sha256"),
    )
    return {"path": _norm(ws, p["path"]), **out}


def _edit(ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    out = ws.edit_text(
        p["path"],
        p["old_text"],
        p["new_text"],
        replace_all=p.get("replace_all", False),
        expected_sha256=p.get("expected_sha256"),
    )
    return {"path": _norm(ws, p["path"]), **out}


def _mkdir(ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    return {"path": _norm(ws, p["path"]), **ws.make_dir(p["path"])}


def _move(ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    out = ws.move(p["source"], p["destination"])
    return {"source": _norm(ws, p["source"]), "destination": _norm(ws, p["destination"]), **out}


def _delete(ws: Workspace, p: dict[str, Any]) -> dict[str, Any]:
    out = ws.delete(p["path"], ok_if_missing=p.get("ok_if_missing", False))
    return {"path": _norm(ws, p["path"]), **out}


# ----------------------------------------------------------------------------- registration
def register(registry: ToolRegistry) -> None:
    limits = ResourceLimits(max_file_bytes=_MAX_FILE)

    def add(
        tool_id: str,
        description: str,
        input_schema: dict[str, Any],
        output_schema: dict[str, Any],
        capability: str,
        effect: SideEffect,
        idempotency: Idempotency,
        handler: Handler,
        *,
        approval: bool = False,
    ) -> None:
        access = WorkspaceAccess.READ if effect is SideEffect.READ else WorkspaceAccess.WRITE
        registry.register(
            ToolSpec(
                tool_id=tool_id,
                version="1.0.0",
                description=description,
                input_schema=input_schema,
                output_schema=output_schema,
                required_capabilities=[capability],
                requires_approval=approval,
                limits=limits,
                timeout_seconds=30,
                side_effect=effect,
                idempotency=idempotency,
                workspace_access=access,
                requires_workspace=True,
            ),
            handler,
        )

    add(
        "fs.read_file",
        "Read a UTF-8 text file inside the approved workspace.",
        _obj(
            {"path": _PATH, "max_bytes": {"type": "integer", "minimum": 1, "maximum": 1_048_576}},
            ["path"],
        ),
        _obj(
            {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "size": {"type": "integer"},
                "sha256": _SHA,
                "truncated": {"type": "boolean"},
            },
            ["path", "content", "size", "sha256", "truncated"],
        ),
        "fs.read",
        SideEffect.READ,
        Idempotency.IDEMPOTENT,
        _wrap(_read),
    )

    add(
        "fs.list_dir",
        "List entries of a directory inside the approved workspace.",
        _obj(
            {
                "path": {"type": "string", "maxLength": 1024},
                "max_entries": {"type": "integer", "minimum": 1, "maximum": 1000},
            },
            [],
        ),
        _obj(
            {
                "path": {"type": "string"},
                "truncated": {"type": "boolean"},
                "entries": {
                    "type": "array",
                    "items": _obj(
                        {
                            "name": {"type": "string"},
                            "type": {"enum": ["file", "dir", "symlink", "other"]},
                            "size": {"type": "integer"},
                        },
                        ["name", "type", "size"],
                    ),
                },
            },
            ["path", "entries", "truncated"],
        ),
        "fs.read",
        SideEffect.READ,
        Idempotency.IDEMPOTENT,
        _wrap(_list),
    )

    add(
        "fs.write_file",
        "Create or atomically replace a UTF-8 text file in the workspace.",
        _obj(
            {
                "path": _PATH,
                "content": {"type": "string", "maxLength": _MAX_FILE},
                "overwrite": {"type": "boolean"},
                "create_parents": {"type": "boolean"},
                "expected_sha256": _SHA,
            },
            ["path", "content"],
        ),
        _obj(
            {
                "path": {"type": "string"},
                "created": {"type": "boolean"},
                "bytes_written": {"type": "integer"},
                "sha256": _SHA,
            },
            ["path", "created", "bytes_written", "sha256"],
        ),
        "fs.write",
        SideEffect.WRITE,
        Idempotency.IDEMPOTENT,
        _wrap(_write),
    )

    add(
        "fs.edit_file",
        "Replace exact text in a workspace file (must match once unless replace_all).",
        _obj(
            {
                "path": _PATH,
                "old_text": {"type": "string", "minLength": 1, "maxLength": 1_048_576},
                "new_text": {"type": "string", "maxLength": 1_048_576},
                "replace_all": {"type": "boolean"},
                "expected_sha256": _SHA,
            },
            ["path", "old_text", "new_text"],
        ),
        _obj(
            {
                "path": {"type": "string"},
                "replacements": {"type": "integer"},
                "sha256": _SHA,
                "bytes_written": {"type": "integer"},
            },
            ["path", "replacements", "sha256", "bytes_written"],
        ),
        "fs.write",
        SideEffect.WRITE,
        Idempotency.CONDITIONAL,
        _wrap(_edit),
    )

    add(
        "fs.make_dir",
        "Create a directory (and parents) inside the workspace.",
        _obj({"path": _PATH}, ["path"]),
        _obj({"path": {"type": "string"}, "created": {"type": "boolean"}}, ["path", "created"]),
        "fs.write",
        SideEffect.WRITE,
        Idempotency.IDEMPOTENT,
        _wrap(_mkdir),
    )

    add(
        "fs.move",
        "Move or rename a file or directory inside the workspace (never overwrites).",
        _obj({"source": _PATH, "destination": _PATH}, ["source", "destination"]),
        _obj(
            {
                "source": {"type": "string"},
                "destination": {"type": "string"},
                "moved": {"type": "boolean"},
            },
            ["source", "destination", "moved"],
        ),
        "fs.write",
        SideEffect.WRITE,
        Idempotency.CONDITIONAL,
        _wrap(_move),
    )

    add(
        "fs.delete",
        "Delete a file or an empty directory. Requires explicit user approval.",
        _obj({"path": _PATH, "ok_if_missing": {"type": "boolean"}}, ["path"]),
        _obj({"path": {"type": "string"}, "deleted": {"type": "boolean"}}, ["path", "deleted"]),
        "fs.delete",
        SideEffect.DESTRUCTIVE,
        Idempotency.CONDITIONAL,
        _wrap(_delete),
        approval=True,
    )
