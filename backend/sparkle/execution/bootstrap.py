"""Composition root: assemble a ready-to-use engine with the built-in tools.

The caller supplies the governance implementation and the approved workspaces; nothing is
approved implicitly. If the sandbox backend is unusable, code execution fails closed.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from sparkle.execution.audit import AuditLog, AuditSink
from sparkle.execution.engine import ExecutionEngine
from sparkle.execution.governance import GovernancePort
from sparkle.execution.journal import ExecutionJournal
from sparkle.execution.process_manager import ProcessManager
from sparkle.execution.registry import ToolRegistry
from sparkle.execution.sandbox import BubblewrapSandbox, Sandbox, UnavailableSandbox
from sparkle.execution.tools import register_default_tools
from sparkle.execution.workspace import Workspace


def build_default_engine(
    *,
    data_dir: Path | str,
    governance: GovernancePort,
    workspaces: Mapping[str, Workspace] | None = None,
    audit: AuditSink | None = None,
    sandbox: Sandbox | None = None,
    max_concurrent: int = 4,
    registry: ToolRegistry | None = None,
) -> ExecutionEngine:
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    processes = ProcessManager()
    if sandbox is None:
        candidate = BubblewrapSandbox(processes)
        ok, detail = candidate.available()
        sandbox = candidate if ok else UnavailableSandbox(detail)
    registry = registry or ToolRegistry()
    if not registry.specs():
        register_default_tools(registry)
    engine = ExecutionEngine(
        registry=registry,
        governance=governance,
        audit=audit or AuditLog(root / "audit.jsonl"),
        journal=ExecutionJournal(root / "journal.sqlite3"),
        sandbox=sandbox,
        processes=processes,
        workspaces=workspaces,
        max_concurrent=max_concurrent,
    )
    engine.recovered = engine.recover()  # type: ignore[attr-defined]
    return engine



@lru_cache(maxsize=1)
def get_execution_engine() -> ExecutionEngine:
    """Return the process-wide engine, backed by persistent Governance and execution journals."""
    from sparkle.execution.config import ExecutionSettings
    from sparkle.governance.bootstrap import build_tool_registry, get_governance_service

    config = ExecutionSettings()
    return build_default_engine(
        data_dir=config.data_dir,
        governance=get_governance_service(),
        registry=build_tool_registry(),
        max_concurrent=config.max_concurrent,
    )
