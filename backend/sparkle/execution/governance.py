"""Governance port and a strict local reference implementation.

The Governance Engineer owns the real policy engine. The Execution Engine depends only on the
`GovernancePort` protocol below, so that engine can be dropped in without touching execution code.
`LocalPolicyGovernance` is a conservative stand-in that enforces the P0 controls from
docs/governance/SECURITY_BASELINE.md so the engine is testable end-to-end today.

Key properties:
- Default deny: agents and system actors hold no capabilities until granted.
- Approvals are *looked up in governance's own store*. A caller-supplied approval object is never
  trusted, so a model cannot mint one.
- Approvals bind to an immutable proposal digest, expire, and can be revoked.
- Only a USER actor can approve; an agent cannot approve its own (or anyone's) action.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import RLock
from typing import Protocol
from uuid import UUID

from sparkle.common.clock import utcnow
from sparkle.common.types import Actor, ActorKind
from sparkle.execution.contracts import (
    ActionProposal,
    ApprovalGrant,
    RiskClass,
    SideEffect,
    ToolSpec,
)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    code: str  # stable reason code, e.g. "ALLOWED", "CAPABILITY_NOT_GRANTED"
    risk_class: RiskClass = RiskClass.LOW
    approval_id: UUID | None = None


class GovernancePort(Protocol):
    def decide(
        self,
        proposal: ActionProposal,
        spec: ToolSpec,
        digest: str,
        approval_id: UUID | None,
    ) -> PolicyDecision: ...


_RISK_BY_EFFECT = {
    SideEffect.NONE: RiskClass.LOW,
    SideEffect.READ: RiskClass.LOW,
    SideEffect.WRITE: RiskClass.MEDIUM,
    SideEffect.DESTRUCTIVE: RiskClass.HIGH,
    SideEffect.EXTERNAL: RiskClass.HIGH,
}


class LocalPolicyGovernance:
    def __init__(self, clock: Callable[[], datetime] = utcnow):
        self._clock = clock
        self._lock = RLock()
        self._grants: dict[str, set[str]] = {}
        self._approvals: dict[UUID, ApprovalGrant] = {}
        self._revoked: set[UUID] = set()

    # --- capability administration (composition root / governance only) -------------------
    def grant_capabilities(self, actor: Actor, capabilities: Iterable[str]) -> None:
        with self._lock:
            self._grants.setdefault(actor.key, set()).update(capabilities)

    def revoke_capabilities(self, actor: Actor, capabilities: Iterable[str] | None = None) -> None:
        with self._lock:
            if capabilities is None:
                self._grants.pop(actor.key, None)
            else:
                self._grants.get(actor.key, set()).difference_update(capabilities)

    # --- approval administration (called by the authenticated approval API only) ----------
    def record_approval(self, grant: ApprovalGrant, *, max_ttl: timedelta | None = None) -> None:
        if grant.granted_by.kind is not ActorKind.USER:
            raise ValueError("only a user actor can grant approval")
        if grant.expires_at <= grant.issued_at:
            raise ValueError("approval must expire after it is issued")
        if max_ttl is not None and grant.expires_at - grant.issued_at > max_ttl:
            raise ValueError("approval lifetime exceeds policy maximum")
        with self._lock:
            self._approvals[grant.approval_id] = grant

    def revoke_approval(self, approval_id: UUID) -> None:
        with self._lock:
            self._revoked.add(approval_id)

    # --- decision ---------------------------------------------------------------------------
    def decide(
        self,
        proposal: ActionProposal,
        spec: ToolSpec,
        digest: str,
        approval_id: UUID | None,
    ) -> PolicyDecision:
        risk = _RISK_BY_EFFECT[spec.side_effect]

        def deny(code: str) -> PolicyDecision:
            return PolicyDecision(False, code, risk)

        actor = proposal.actor
        if actor.kind not in spec.allowed_actor_kinds:
            return deny("ACTOR_KIND_NOT_ALLOWED")

        with self._lock:
            if actor.kind is not ActorKind.USER:  # users hold implicit capabilities (ADR-0006)
                held = self._grants.get(actor.key, set())
                if not set(spec.required_capabilities) <= held:
                    return deny("CAPABILITY_NOT_GRANTED")

            if not spec.requires_approval:
                return PolicyDecision(True, "ALLOWED", risk)

            if approval_id is None:
                return deny("APPROVAL_REQUIRED")
            grant = self._approvals.get(approval_id)
            if grant is None:
                return deny("APPROVAL_UNKNOWN")
            if approval_id in self._revoked:
                return deny("APPROVAL_REVOKED")
            if not (grant.issued_at <= self._clock() < grant.expires_at):
                return deny("APPROVAL_EXPIRED")
            if not hmac.compare_digest(grant.proposal_digest, digest):
                return deny("APPROVAL_DIGEST_MISMATCH")
            if grant.granted_by.kind is not ActorKind.USER:
                return deny("APPROVER_NOT_USER")
            return PolicyDecision(True, "ALLOWED_WITH_APPROVAL", risk, approval_id)
