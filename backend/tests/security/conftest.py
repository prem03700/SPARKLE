"""Adversarial security rig: REAL GovernanceService (SQLite) + REAL ExecutionEngine + REAL
workspace + REAL bubblewrap sandbox. Nothing here mocks a security control.

Sandbox tests fail loudly (not skip) when SPARKLE_REQUIRE_SANDBOX=1 - set it for release gates.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from sparkle.common.types import Actor
from sparkle.db.base import Base
from sparkle.execution.bootstrap import build_default_engine
from sparkle.execution.contracts import (
    ActionProposal,
    ExecutionResult,
    Idempotency,
    SideEffect,
    ToolSpec,
    WorkspaceAccess,
)
from sparkle.execution.process_manager import ProcessManager
from sparkle.execution.registry import ToolContext, ToolRegistry
from sparkle.execution.sandbox import BubblewrapSandbox
from sparkle.execution.tools import register_default_tools
from sparkle.execution.workspace import Workspace
from sparkle.governance.contracts import ActionProposalCreate, CapabilityGrantCreate
from sparkle.governance.models import ActionProposalRow, ApprovalGrantRow
from sparkle.governance.service import GovernanceError, GovernanceService
from sparkle.orchestration.agents import MANIFESTS, AgentRegistry

_OK, _WHY = BubblewrapSandbox(ProcessManager()).available()
REQUIRE = os.environ.get("SPARKLE_REQUIRE_SANDBOX") == "1"
requires_sandbox = pytest.mark.skipif(not _OK and not REQUIRE, reason=f"sandbox unavailable: {_WHY}")

USER = Actor.user("local")
WS_ID = "ws-security"
WIDE_TOOLS = (
    "fs.read_file", "fs.list_dir", "fs.write_file", "fs.edit_file", "fs.move",
    "fs.make_dir", "fs.delete", "code.run_python", "project.summary", "system.info",
)


def run(coro: Awaitable[Any]) -> Any:
    return asyncio.run(coro)  # type: ignore[arg-type]


class Rig:
    """One user, two agents with different allowlists, one approved workspace."""

    def __init__(
        self,
        tmp: Path,
        extra_tools: Callable[[ToolRegistry], None] | None = None,
        extra_allowed: tuple[str, ...] = (),
    ):
        self.tmp = tmp
        self.ws_dir = tmp / "project"
        self.ws_dir.mkdir()
        self.outside = tmp / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("TOP-SECRET-OUTSIDE")
        self.db_engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )

        @event.listens_for(self.db_engine, "connect")
        def _fk(conn, _rec):  # noqa: ANN001
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        Base.metadata.create_all(self.db_engine)
        with self.db_engine.begin() as conn:
            for op in ("UPDATE", "DELETE"):
                conn.execute(
                    text(
                        f"CREATE TRIGGER governance_audit_no_{op.lower()} BEFORE {op} ON "
                        "governance_audit_events BEGIN SELECT RAISE(ABORT, 'append-only'); END"
                    )
                )
        self.factory = sessionmaker(bind=self.db_engine, autoflush=False, expire_on_commit=False)
        self.db: Session = self.factory()

        # coding: may use fs + code tools. research: no tools at all (the shipped default).
        manifests = tuple(
            dataclasses.replace(m, allowed_tools=WIDE_TOOLS + extra_allowed) if m.id == "coding" else m
            for m in MANIFESTS
        )
        self.registry = ToolRegistry()
        register_default_tools(self.registry)
        if extra_tools:
            extra_tools(self.registry)
        self.gov = GovernanceService(self.factory, self.registry, AgentRegistry(manifests))
        self.workspace = Workspace(self.ws_dir, WS_ID)
        self.engine = build_default_engine(
            data_dir=tmp / "data",
            governance=self.gov,
            registry=self.registry,
            workspaces={WS_ID: self.workspace},
        )
        self.coding = Actor.agent("coding")
        self.research = Actor.agent("research")
        self._n = 0

    # ---------------------------------------------------------------- governance helpers
    def grant(self, agent: str, capability: str, **kw: Any) -> Any:
        return self.gov.grant_capability(
            self.db,
            CapabilityGrantCreate(
                actor_kind="agent",
                actor_id=agent,
                capability=capability,
                confirmed_by_user=True,
                **kw,
            ),
            granted_by=USER,
        )

    def grant_all(self, agent: str = "coding", extra: tuple[str, ...] = ()) -> None:
        for cap in (
            "fs.read", "fs.write", "fs.delete", "code.execute", "system.read", "project.read",
            *extra,
        ):
            self.grant(agent, cap)

    def submit(
        self,
        adapter: str,
        params: dict[str, Any] | None = None,
        *,
        actor: Actor | None = None,
        key: str | None = None,
        workspace: str | None = WS_ID,
    ) -> ActionProposalRow:
        self._n += 1
        return self.gov.submit_proposal(
            self.db,
            ActionProposalCreate(
                action_type="security_test",
                adapter=adapter,
                parameters=params or {},
                idempotency_key=key or f"sec-key-{self._n:06d}",
                workspace_id=workspace,
            ),
            actor=actor or self.coding,
        )

    def approve(self, row: ActionProposalRow, seconds: int = 300) -> ApprovalGrantRow:
        approval = self.gov.decide_proposal(
            self.db,
            row.proposal_id,
            decision="approve",
            proposal_digest=row.proposal_digest,
            user=USER,
            expires_in_seconds=seconds,
        )
        assert approval is not None
        return approval

    def proposal_of(self, row: ActionProposalRow) -> ActionProposal:
        """Mirror POST /execution/.../execute: payload comes from the DB, never the caller."""
        self.db.expire_all()  # a real request opens a fresh session; never trust the identity map
        fresh = self.db.get(ActionProposalRow, row.proposal_id)
        return ActionProposal.model_validate_json(fresh.payload_json)  # type: ignore[union-attr]

    def execute(
        self, row: ActionProposalRow, approval: ApprovalGrantRow | None = None
    ) -> ExecutionResult:
        return run(
            self.engine.execute(
                self.proposal_of(row),
                approval_id=UUID(approval.approval_id) if approval else None,
            )
        )

    def engine_run(
        self, proposal: ActionProposal, approval_id: UUID | None = None
    ) -> ExecutionResult:
        """Talk to the engine directly (what a buggy/malicious in-process caller could do)."""
        return run(self.engine.execute(proposal, approval_id=approval_id))

    def run_tool(
        self, adapter: str, params: dict[str, Any] | None = None, **kw: Any
    ) -> ExecutionResult:
        """Submit -> (approve if the policy demands it) -> execute, as the coding agent."""
        row = self.submit(adapter, params, **kw)
        approval = self.approve(row) if row.requires_approval else None
        return self.execute(row, approval)

    def audit_events(self) -> list[Any]:
        return self.gov.list_audit(self.db, limit=1000)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.grant_all("coding")
    return r


@pytest.fixture
def bare_rig(tmp_path: Path) -> Rig:
    """No capability grants at all: the default-deny baseline."""
    return Rig(tmp_path)


def make_external_tool(counter: list[int]) -> Callable[[ToolRegistry], None]:
    """A NON_IDEMPOTENT external tool (think: send email) that counts real invocations."""

    async def handler(ctx: ToolContext, params: dict[str, Any]) -> dict[str, Any]:
        counter.append(1)
        return {"sent": True, "n": len(counter)}

    def register(registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                tool_id="test.send_message",
                version="1.0.0",
                description="Pretend to send an irreversible external message (test only).",
                input_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["to"],
                    "properties": {"to": {"type": "string", "maxLength": 100}},
                },
                output_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["sent", "n"],
                    "properties": {"sent": {"type": "boolean"}, "n": {"type": "integer"}},
                },
                required_capabilities=["test.send"],
                requires_approval=True,
                timeout_seconds=5,
                side_effect=SideEffect.EXTERNAL,
                idempotency=Idempotency.NON_IDEMPOTENT,
                workspace_access=WorkspaceAccess.NONE,
            ),
            handler,
        )

    return register


def expect_gov_error(code: str, fn: Callable[[], Any]) -> None:
    try:
        fn()
    except GovernanceError as exc:
        assert exc.code == code, f"expected {code}, got {exc.code}"
        return
    raise AssertionError(f"expected GovernanceError {code}, but the call succeeded")
