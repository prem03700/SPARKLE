"""SPARKLE Gen 4 Execution Engine: governed, sandboxed execution of authorized operations.

See docs/architecture/EXECUTION_ENGINE.md and ADR-0004.
"""

from sparkle.execution.contracts import (
    CONTRACT_VERSION,
    ActionProposal,
    ActorRef,
    ApprovalGrant,
    ExecutionResult,
    ExecutionState,
    ResultStatus,
    ToolSpec,
)

__all__ = [
    "CONTRACT_VERSION",
    "ActionProposal",
    "ActorRef",
    "ApprovalGrant",
    "ExecutionResult",
    "ExecutionState",
    "ResultStatus",
    "ToolSpec",
]
