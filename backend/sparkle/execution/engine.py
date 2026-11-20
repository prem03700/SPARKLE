"""Execution Engine: the only path from an ActionProposal to a host side-effect.

Pipeline (ADR-0004): resolve tool -> validate input -> governance decision (capability + digest-bound
approval) -> workspace scoping -> idempotency admission -> run under timeout/cancel -> validate
output -> journal -> audit. Every stage is audited; every rejection happens *before* any side effect.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sparkle.common.clock import utcnow
from sparkle.common.types import Actor, ActorKind
from sparkle.execution.audit import AuditSink, params_shape, redact
from sparkle.execution.contracts import (
    ActionProposal,
    ErrorInfo,
    ExecutionResult,
    ExecutionState,
    Idempotency,
    ResultStatus,
    ToolSpec,
    WorkspaceAccess,
    canonical_json,
)
from sparkle.execution.errors import (
    ExecutionError,
    OutputInvalid,
    PolicyDenied,
    ValidationFailed,
)
from sparkle.execution.governance import GovernancePort
from sparkle.execution.journal import ExecutionJournal, InterruptedExecution
from sparkle.execution.process_manager import ProcessManager
from sparkle.execution.registry import ToolContext, ToolRegistry
from sparkle.execution.sandbox import Sandbox
from sparkle.execution.workspace import Workspace

MAX_PARAMS_BYTES = 8 * 1024 * 1024


class ReadOnlyWorkspace:
    """Handed to READ-only tools so a bug in a handler cannot mutate the workspace."""

    _ALLOWED = frozenset(
        {
            "read_text",
            "list_dir",
            "iter_files",
            "snapshot_to",
            "workspace_id",
            "max_file_bytes",
            "parts",  # lexical path validation only; needed by read tools to normalise paths
        }
    )

    def __init__(self, workspace: Workspace):
        object.__setattr__(self, "_ws", workspace)

    def __getattr__(self, name: str) -> Any:
        if name in self._ALLOWED:
            return getattr(object.__getattribute__(self, "_ws"), name)
        raise AttributeError(f"read-only workspace does not expose '{name}'")

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("read-only workspace")


@dataclass
class _Running:
    task: asyncio.Task[dict[str, Any]]
    actor_key: str
    cancel_requested: bool = False


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class ExecutionEngine:
    def __init__(
        self,
        *,
        registry: ToolRegistry,
        governance: GovernancePort,
        audit: AuditSink,
        journal: ExecutionJournal,
        sandbox: Sandbox,
        processes: ProcessManager,
        workspaces: Mapping[str, Workspace] | None = None,
        max_concurrent: int = 4,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.registry = registry
        self.governance = governance
        self.audit = audit
        self.journal = journal
        self.sandbox = sandbox
        self.processes = processes
        self.workspaces: dict[str, Workspace] = dict(workspaces or {})
        self.max_concurrent = max_concurrent
        self._clock = clock
        self._running: dict[UUID, _Running] = {}

    # ================================================================== public API
    async def execute(
        self, proposal: ActionProposal, *, approval_id: UUID | None = None
    ) -> ExecutionResult:
        started = time.monotonic()
        eid = proposal.request_id
        self.audit.record(
            "exec.requested",
            execution_id=str(eid),
            correlation_id=str(proposal.correlation_id),
            actor=proposal.actor.key,
            adapter=proposal.adapter,
            params=params_shape(proposal.parameters),
        )

        # ---- 1. resolve the tool (default deny) ------------------------------------------
        try:
            tool = self.registry.get(proposal.adapter)
        except ExecutionError as exc:
            return self._reject(proposal, exc.code, exc.message, None, started)
        spec = tool.spec
        if proposal.adapter_version is not None and proposal.adapter_version != spec.version:
            return self._reject(
                proposal, "VERSION_MISMATCH", "tool version differs from request", None, started
            )

        # ---- 2. validate input ------------------------------------------------------------
        try:
            if len(canonical_json(proposal.parameters)) > MAX_PARAMS_BYTES:
                raise ValidationFailed("parameters exceed the size limit")
            self.registry.validate_input(tool, proposal.parameters)
        except (ValueError, TypeError):
            return self._reject(
                proposal, "VALIDATION_FAILED", "parameters are not valid JSON data", None, started
            )
        except ExecutionError as exc:
            return self._reject(proposal, exc.code, exc.message, None, started)

        # ---- 3. governance: capability + approval bound to the immutable digest ----------
        digest = proposal.digest_for(spec.version)
        decision = self.governance.decide(proposal, spec, digest, approval_id)
        self.audit.record(
            "policy.decision",
            execution_id=str(eid),
            actor=proposal.actor.key,
            adapter=proposal.adapter,
            digest=digest,
            allowed=decision.allowed,
            reason_code=decision.code,
            risk=decision.risk_class.value,
            approval_id=str(decision.approval_id) if decision.approval_id else None,
        )
        if not decision.allowed:
            return self._reject(
                proposal, decision.code, "denied by policy", digest, started, audited=True
            )

        # ---- 4. scope the workspace to what the spec declared ---------------------------
        try:
            workspace = self._scope_workspace(proposal, spec)
        except ExecutionError as exc:
            return self._reject(proposal, exc.code, exc.message, digest, started)

        # ---- 5. admission: concurrency, then idempotency (no awaits in between) ---------
        if len(self._running) >= self.max_concurrent:
            return self._reject(
                proposal, "BUSY", "too many executions in flight", digest, started, retryable=True
            )
        admitted = self.journal.begin(
            execution_id=str(eid),
            actor_key=proposal.actor.key,
            idempotency_key=proposal.idempotency_key,
            digest=digest,
            adapter=spec.tool_id,
            tool_version=spec.version,
            idempotency=spec.idempotency,
        )
        if admitted.kind == "replay" and admitted.result_json:
            replay = ExecutionResult.model_validate_json(admitted.result_json)
            replay = replay.model_copy(update={"replayed": True})
            self.audit.record(
                "exec.replayed",
                execution_id=str(replay.execution_id),
                request_id=str(eid),
                digest=digest,
                actor=proposal.actor.key,
            )
            return replay
        if admitted.kind != "new":
            code, text, retry = {
                "in_progress": ("IN_PROGRESS", "an execution with this key is still running", True),
                "conflict": (
                    "IDEMPOTENCY_CONFLICT",
                    "idempotency key was used with a different action",
                    False,
                ),
            }.get(
                admitted.kind,
                (
                    "RESUBMISSION_REQUIRES_NEW_KEY",
                    "a previous attempt may have partly run; use a new key",
                    False,
                ),
            )
            return self._reject(proposal, code, text, digest, started, retryable=retry)

        # ---- 6. run ----------------------------------------------------------------------
        ctx = ToolContext(
            execution_id=eid,
            actor=proposal.actor,
            spec=spec,
            workspace=workspace,  # type: ignore[arg-type]
            sandbox=self.sandbox,
            processes=self.processes,
        )
        inner = asyncio.ensure_future(tool.handler(ctx, proposal.parameters))
        running = _Running(inner, proposal.actor.key)  # type: ignore[arg-type]
        self._running[eid] = running
        self.audit.record(
            "exec.started",
            execution_id=str(eid),
            digest=digest,
            adapter=spec.tool_id,
            tool_version=spec.version,
            attempt=admitted.attempt,
        )

        data: dict[str, Any] | None = None
        error: ErrorInfo | None = None
        state = ExecutionState.FAILED
        try:
            done, _ = await asyncio.wait({inner}, timeout=spec.timeout_seconds)
            if not done:
                inner.cancel()
                await self._settle(inner)
                state = ExecutionState.TIMED_OUT
                error = ErrorInfo(
                    code="TIMEOUT",
                    message="execution exceeded its time limit",
                    retryable=spec.idempotency is not Idempotency.NON_IDEMPOTENT,
                )
            else:
                state, data, error = self._collect(inner, tool, spec, running)
        except asyncio.CancelledError:
            # the *caller* of execute() was cancelled: still stop the work and record it
            inner.cancel()
            await self._settle(inner)
            self._finalise(
                eid,
                proposal,
                digest,
                ExecutionState.CANCELLED,
                None,
                ErrorInfo(code="CANCELLED", message="execution was cancelled"),
                started,
                admitted.attempt,
            )
            raise
        finally:
            self._running.pop(eid, None)

        return self._finalise(eid, proposal, digest, state, data, error, started, admitted.attempt)

    async def cancel(self, execution_id: UUID, *, actor: Actor) -> bool:
        """Stop a running execution. Agents may only cancel their own; users may cancel any."""
        running = self._running.get(execution_id)
        if running is None:
            return False
        if actor.kind is not ActorKind.USER and actor.key != running.actor_key:
            raise PolicyDenied("only the requesting actor or a user may cancel")
        running.cancel_requested = True
        self.audit.record("exec.cancel_requested", execution_id=str(execution_id), actor=actor.key)
        self.processes.kill(execution_id, "cancelled")  # immediate, tree-wide
        running.task.cancel()
        return True

    def recover(self) -> list[InterruptedExecution]:
        """Call once at start-up, before accepting work, after an unclean shutdown."""
        safe = {
            s.tool_id: s.idempotency is not Idempotency.NON_IDEMPOTENT
            for s in self.registry.specs()
        }
        items = self.journal.mark_interrupted(safe)
        for item in items:
            self.audit.record(
                "exec.interrupted",
                execution_id=item.execution_id,
                actor=item.actor_key,
                adapter=item.adapter,
                retry_safe=item.retry_safe,
            )
        return items

    async def shutdown(self) -> None:
        self.processes.terminate_all()
        tasks = [r.task for r in self._running.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # ================================================================== internals
    def _scope_workspace(self, proposal: ActionProposal, spec: ToolSpec) -> Any:
        if spec.workspace_access is WorkspaceAccess.NONE:
            return None
        ws_id = proposal.workspace_id
        if ws_id is None:
            if spec.requires_workspace:
                raise ExecutionError("a workspace is required", code="WORKSPACE_REQUIRED")
            return None
        workspace = self.workspaces.get(ws_id)
        if workspace is None:
            raise ExecutionError("workspace is not approved", code="WORKSPACE_NOT_APPROVED")
        return (
            workspace
            if spec.workspace_access is WorkspaceAccess.WRITE
            else ReadOnlyWorkspace(workspace)
        )

    @staticmethod
    async def _settle(task: asyncio.Future[Any]) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=10)
        except BaseException:  # noqa: BLE001, S110 - settling a cancelled task is best-effort
            pass

    def _collect(
        self, task: asyncio.Task[dict[str, Any]], tool: Any, spec: ToolSpec, running: _Running
    ) -> tuple[ExecutionState, dict[str, Any] | None, ErrorInfo | None]:
        try:
            data = task.result()
        except asyncio.CancelledError:
            return (
                ExecutionState.CANCELLED,
                None,
                ErrorInfo(code="CANCELLED", message="execution was cancelled"),
            )
        except ExecutionError as exc:
            return (
                ExecutionState.FAILED,
                None,
                ErrorInfo(code=exc.code, message=redact(exc.message, 300), retryable=exc.retryable),
            )
        except Exception as exc:  # noqa: BLE001 - unknown handler bug: never leak details
            self.audit.record(
                "exec.handler_error", adapter=spec.tool_id, error_type=type(exc).__name__
            )
            return (
                ExecutionState.FAILED,
                None,
                ErrorInfo(code="TOOL_FAILURE", message="the tool failed unexpectedly"),
            )
        try:
            self.registry.validate_output(tool, data)
            size = len(
                json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
                    "utf-8"
                )
            )
            if size > 2 * spec.limits.max_output_bytes + 65536:
                raise OutputInvalid("tool output exceeds the size limit")
        except (ValueError, TypeError):
            return (
                ExecutionState.FAILED,
                None,
                ErrorInfo(code="OUTPUT_INVALID", message="tool output is not valid JSON data"),
            )
        except ExecutionError as exc:
            return (
                ExecutionState.FAILED,
                None,
                ErrorInfo(code=exc.code, message=redact(exc.message, 300)),
            )
        return ExecutionState.SUCCEEDED, data, None

    def _finalise(
        self,
        eid: UUID,
        proposal: ActionProposal,
        digest: str,
        state: ExecutionState,
        data: dict[str, Any] | None,
        error: ErrorInfo | None,
        started: float,
        attempt: int,
    ) -> ExecutionResult:
        if state is ExecutionState.SUCCEEDED:
            status = ResultStatus.SUCCESS
        elif error is not None and error.retryable:
            status = ResultStatus.RETRYABLE_FAILURE
        else:
            status = ResultStatus.PERMANENT_FAILURE
        result = ExecutionResult(
            request_id=proposal.request_id,
            execution_id=eid,
            status=status,
            state=state,
            data=data,
            error=error,
            proposal_digest=digest,
            duration_ms=_ms(started),
            attempt=attempt,
        )
        self.journal.finish(
            str(eid),
            state,
            result_json=result.model_dump_json() if state is ExecutionState.SUCCEEDED else None,
            error_code=error.code if error else None,
        )
        self.audit.record(
            "exec.finished",
            execution_id=str(eid),
            actor=proposal.actor.key,
            adapter=proposal.adapter,
            digest=digest,
            state=state.value,
            status=status.value,
            error_code=error.code if error else None,
            duration_ms=result.duration_ms,
            output_bytes=len(json.dumps(data, default=str)) if data else 0,
            attempt=attempt,
        )
        return result

    def _reject(
        self,
        proposal: ActionProposal,
        code: str,
        message: str,
        digest: str | None,
        started: float,
        *,
        retryable: bool = False,
        audited: bool = False,
    ) -> ExecutionResult:
        self.audit.record(
            "exec.rejected",
            execution_id=str(proposal.request_id),
            actor=proposal.actor.key,
            adapter=proposal.adapter,
            digest=digest,
            reason_code=code,
        )
        return ExecutionResult(
            request_id=proposal.request_id,
            execution_id=proposal.request_id,
            status=ResultStatus.REJECTED,
            state=ExecutionState.REJECTED,
            error=ErrorInfo(code=code, message=redact(message, 300), retryable=retryable),
            proposal_digest=digest,
            duration_ms=_ms(started),
        )
