"""Typed execution errors.

Messages are deliberately generic: they must never echo host paths, parameter values or secrets,
because they flow into audit records, journals and model-visible results.
"""

from __future__ import annotations


class ExecutionError(Exception):
    """Base class. `code` is machine-readable and stable; `retryable` is advisory."""

    code = "EXECUTION_ERROR"
    retryable = False

    def __init__(
        self, message: str = "", *, code: str | None = None, retryable: bool | None = None
    ):
        super().__init__(message or self.code)
        self.message = message or self.code
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable


class ValidationFailed(ExecutionError):
    code = "VALIDATION_FAILED"


class UnknownTool(ExecutionError):
    code = "UNKNOWN_TOOL"


class PolicyDenied(ExecutionError):
    code = "POLICY_DENIED"


class ApprovalRequired(PolicyDenied):
    code = "APPROVAL_REQUIRED"


class ApprovalInvalid(PolicyDenied):
    code = "APPROVAL_INVALID"


class WorkspaceViolation(ExecutionError):
    code = "WORKSPACE_VIOLATION"


class SandboxUnavailable(ExecutionError):
    code = "SANDBOX_UNAVAILABLE"


class ToolFailure(ExecutionError):
    code = "TOOL_FAILURE"


class OutputInvalid(ExecutionError):
    code = "OUTPUT_INVALID"


class Busy(ExecutionError):
    code = "BUSY"
    retryable = True


class IdempotencyConflict(ExecutionError):
    code = "IDEMPOTENCY_CONFLICT"
