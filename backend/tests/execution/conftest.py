"""Shared fixtures for Execution Engine tests.

Sandbox-dependent tests are skipped when bubblewrap cannot run, *unless* SPARKLE_REQUIRE_SANDBOX=1
(set this in CI / release verification so a missing sandbox fails loudly instead of skipping).
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from sparkle.common.types import Actor
from sparkle.execution.bootstrap import build_default_engine
from sparkle.execution.contracts import ActionProposal, ActorRef, ApprovalGrant, ExecutionResult
from sparkle.execution.governance import LocalPolicyGovernance
from sparkle.execution.process_manager import ProcessManager
from sparkle.execution.sandbox import BubblewrapSandbox
from sparkle.execution.workspace import Workspace

_SANDBOX_OK, _SANDBOX_WHY = BubblewrapSandbox(ProcessManager()).available()
REQUIRE = os.environ.get("SPARKLE_REQUIRE_SANDBOX") == "1"

requires_sandbox = pytest.mark.skipif(
    not _SANDBOX_OK and not REQUIRE, reason=f"sandbox unavailable: {_SANDBOX_WHY}"
)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Env:
    """A fully wired engine with one approved workspace and one least-privilege agent."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.ws_dir = tmp / "project"
        self.ws_dir.mkdir()
        self.outside = tmp / "outside"
        self.outside.mkdir()
        self.now = datetime.now(UTC)
        self.gov = LocalPolicyGovernance(clock=lambda: self.now)
        self.agent = Actor.agent("coding")
        self.other_agent = Actor.agent("research")
        self.user = Actor.user("local")
        self.gov.grant_capabilities(
            self.agent, ["fs.read", "fs.write", "code.execute", "system.read", "project.read"]
        )
        self.gov.grant_capabilities(self.other_agent, ["fs.read"])
        self.workspace = Workspace(self.ws_dir, "w1")
        self.engine = build_default_engine(
            data_dir=tmp / "data", governance=self.gov, workspaces={"w1": self.workspace}
        )
        self._n = 0

    def proposal(
        self,
        adapter: str,
        params: dict[str, Any] | None = None,
        *,
        actor: Actor | None = None,
        key: str | None = None,
        workspace: str | None = "w1",
    ) -> ActionProposal:
        self._n += 1
        return ActionProposal(
            actor=ActorRef.of(actor or self.agent),
            action_type="test",
            adapter=adapter,
            parameters=params or {},
            idempotency_key=key or f"test-key-{self._n:06d}",
            workspace_id=workspace,
        )

    def approve(
        self, proposal: ActionProposal, *, ttl: timedelta = timedelta(minutes=5)
    ) -> UUID:
        spec = self.engine.registry.get(proposal.adapter).spec
        grant = ApprovalGrant(
            proposal_digest=proposal.digest_for(spec.version),
            granted_by=ActorRef.of(self.user),
            issued_at=self.now - timedelta(seconds=1),
            expires_at=self.now + ttl,
        )
        self.gov.record_approval(grant)
        return grant.approval_id

    def call(
        self, adapter: str, params: dict[str, Any] | None = None, **kw: Any
    ) -> ExecutionResult:
        approval = kw.pop("approval_id", None)
        return run(self.engine.execute(self.proposal(adapter, params, **kw), approval_id=approval))


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)
