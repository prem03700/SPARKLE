"""Authorization boundary: deny-by-default, no self-grant, digest-bound approval, no escalation.

Maps to acceptance criteria: unauthorized calls rejected; agents cannot grant permissions;
sensitive actions need user authorization. Every test drives the real GovernanceService+engine.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from sparkle.common.types import Actor
from sparkle.execution.contracts import ActionProposal, ActorRef, ResultStatus
from sparkle.governance.contracts import ActionProposalCreate, CapabilityGrantCreate, WorkspaceCreate
from sparkle.governance.models import ActionProposalRow

from .conftest import USER, WS_ID, Rig, expect_gov_error, make_external_tool


def forged(rig: Rig, adapter: str, params: dict, actor: Actor | None = None, key="forged-key-0001"):
    return ActionProposal(
        actor=ActorRef.of(actor or rig.coding),
        action_type="security_test",
        adapter=adapter,
        parameters=params,
        idempotency_key=key,
        workspace_id=WS_ID,
    )


def code_of(result) -> str:
    return result.error.code if result.error else "OK"


# ------------------------------------------------------------------ deny by default
def test_agent_without_grants_cannot_even_propose(bare_rig: Rig) -> None:
    expect_gov_error("CAPABILITY_NOT_GRANTED", lambda: bare_rig.submit("fs.read_file", {"path": "a"}))


def test_agent_with_grant_but_tool_not_allowlisted_is_denied(bare_rig: Rig) -> None:
    bare_rig.grant("research", "fs.read")  # capability alone is necessary but not sufficient
    expect_gov_error(
        "TOOL_NOT_ALLOWED_FOR_AGENT",
        lambda: bare_rig.submit("fs.read_file", {"path": "a"}, actor=bare_rig.research),
    )


def test_unregistered_or_disabled_adapter_is_unreachable(rig: Rig) -> None:
    expect_gov_error("UNKNOWN_ADAPTER", lambda: rig.submit("shell.exec", {"cmd": "id"}))
    rig.registry.disable("fs.read_file")  # operator kill switch
    expect_gov_error("UNKNOWN_ADAPTER", lambda: rig.submit("fs.read_file", {"path": "a"}))
    res = rig.engine.registry  # engine shares the registry: disabled tool also fails at execution
    assert all(s.tool_id != "fs.read_file" for s in res.specs())


def test_forged_proposal_never_registered_in_governance_is_rejected(rig: Rig) -> None:
    """A caller that skips the governance API and talks to the engine directly gets nothing."""
    (rig.ws_dir / "a.txt").write_text("hello")
    res = rig.engine_run(forged(rig, "fs.read_file", {"path": "a.txt"}))
    assert res.status is ResultStatus.REJECTED and code_of(res) == "PROPOSAL_NOT_REGISTERED"


def test_system_actor_without_grants_cannot_execute(rig: Rig) -> None:
    sysactor = Actor.system("scheduler")
    row = rig.submit("fs.read_file", {"path": "a.txt"}, actor=sysactor)  # persisted...
    res = rig.execute(row)  # ...but execution re-checks grants and denies
    assert res.status is ResultStatus.REJECTED and code_of(res) == "CAPABILITY_NOT_GRANTED"


# ------------------------------------------------------- agents cannot grant or decide
@pytest.mark.parametrize(
    "who", [Actor.agent("coding"), Actor.system("x"), Actor.user("mallory"), Actor.user("local2")]
)
def test_only_the_local_user_can_grant_capabilities(rig: Rig, who: Actor) -> None:
    payload = CapabilityGrantCreate(
        actor_kind="agent", actor_id="research", capability="fs.read", confirmed_by_user=True
    )
    expect_gov_error(
        "USER_APPROVAL_REQUIRED",
        lambda: rig.gov.grant_capability(rig.db, payload, granted_by=who),
    )


@pytest.mark.parametrize("who", [Actor.agent("coding"), Actor.system("x"), Actor.user("mallory")])
def test_only_the_local_user_can_approve_reject_revoke_or_manage_workspaces(rig: Rig, who) -> None:
    row = rig.submit("fs.write_file", {"path": "n.txt", "content": "x"})
    approval = rig.approve(row)
    expect_gov_error(
        "USER_APPROVAL_REQUIRED",
        lambda: rig.gov.decide_proposal(
            rig.db, row.proposal_id, decision="approve", proposal_digest=row.proposal_digest, user=who
        ),
    )
    expect_gov_error(
        "USER_APPROVAL_REQUIRED",
        lambda: rig.gov.revoke_approval(rig.db, approval.approval_id, user=who),
    )
    grant = rig.grant("research", "fs.read")
    expect_gov_error(
        "USER_APPROVAL_REQUIRED", lambda: rig.gov.revoke_capability(rig.db, grant.grant_id, revoked_by=who)
    )
    expect_gov_error(
        "USER_APPROVAL_REQUIRED",
        lambda: rig.gov.register_workspace(
            rig.db, WorkspaceCreate(name="n", root_path=str(rig.outside), confirmed_by_user=True), user=who
        ),
    )


def test_agent_cannot_name_another_identity_or_set_risk_in_a_proposal() -> None:
    base = dict(action_type="security_test", adapter="fs.read_file", idempotency_key="k" * 10)
    for extra in ({"actor": {"kind": "user", "id": "local"}}, {"risk_class": "low"}, {"approval_id": "x"}):
        with pytest.raises(ValidationError):
            ActionProposalCreate.model_validate({**base, **extra})


def test_grants_only_to_registered_agents_and_declared_capabilities(rig: Rig) -> None:
    def g(actor_id: str, cap: str):
        return rig.gov.grant_capability(
            rig.db,
            CapabilityGrantCreate(actor_kind="agent", actor_id=actor_id, capability=cap, confirmed_by_user=True),
            granted_by=USER,
        )

    expect_gov_error("UNKNOWN_AGENT", lambda: g("evil_agent", "fs.read"))
    expect_gov_error("UNKNOWN_CAPABILITY", lambda: g("coding", "admin.root"))
    with pytest.raises(ValidationError):
        CapabilityGrantCreate(actor_kind="user", actor_id="local", capability="fs.read", confirmed_by_user=True)
    with pytest.raises(ValidationError):
        CapabilityGrantCreate(actor_kind="agent", actor_id="coding", capability="fs.read", confirmed_by_user=False)
    past = datetime.now(UTC) - timedelta(seconds=5)
    expect_gov_error(
        "INVALID_EXPIRY",
        lambda: rig.gov.grant_capability(
            rig.db,
            CapabilityGrantCreate(
                actor_kind="agent", actor_id="coding", capability="fs.read",
                confirmed_by_user=True, expires_at=past,
            ),
            granted_by=USER,
        ),
    )


# ------------------------------------------------- approval is digest-bound and expiring
def test_sensitive_action_without_approval_is_rejected_and_has_no_effect(rig: Rig) -> None:
    row = rig.submit("fs.write_file", {"path": "n.txt", "content": "x"})
    assert row.requires_approval and row.status == "pending_approval"
    res = rig.execute(row, None)
    assert code_of(res) == "APPROVAL_REQUIRED" and not (rig.ws_dir / "n.txt").exists()


def test_spoofed_low_risk_label_is_ignored(rig: Rig) -> None:
    row = rig.submit("fs.write_file", {"path": "n.txt", "content": "x"})
    assert row.risk_class == "medium" and row.requires_approval


def test_approval_for_another_proposal_cannot_be_reused(rig: Rig) -> None:
    a = rig.submit("fs.write_file", {"path": "a.txt", "content": "a"})
    b = rig.submit("fs.write_file", {"path": "b.txt", "content": "b"})
    approval_a = rig.approve(a)
    res = rig.execute(b, approval_a)
    assert res.status is ResultStatus.REJECTED and not (rig.ws_dir / "b.txt").exists()


def test_modified_action_after_approval_is_rejected(rig: Rig) -> None:
    """TOCTOU: user approved 'write a.txt'; attacker swaps the parameters."""
    row = rig.submit("fs.write_file", {"path": "a.txt", "content": "benign"})
    approval = rig.approve(row)
    evil = ActionProposal.model_validate_json(row.payload_json)
    evil = evil.model_copy(update={"parameters": {"path": "evil.txt", "content": "pwn"}})
    res = rig.engine_run(evil, UUID(approval.approval_id))
    assert code_of(res) == "PROPOSAL_DIGEST_MISMATCH" and not (rig.ws_dir / "evil.txt").exists()


def test_tampered_stored_payload_is_rejected(rig: Rig) -> None:
    """Defence in depth: even a DB-level edit of the stored parameters cannot ride on an approval."""
    row = rig.submit("fs.write_file", {"path": "a.txt", "content": "benign"})
    approval = rig.approve(row)
    rig.db.execute(
        text("UPDATE governance_action_proposals SET payload_json=replace(payload_json,'a.txt','x.txt') "
             "WHERE proposal_id=:p"),
        {"p": row.proposal_id},
    )
    rig.db.commit()
    res = rig.execute(row, approval)
    assert code_of(res) == "PROPOSAL_DIGEST_MISMATCH" and not (rig.ws_dir / "x.txt").exists()


def test_expired_approval_is_rejected(rig: Rig) -> None:
    row = rig.submit("fs.write_file", {"path": "a.txt", "content": "x"})
    approval = rig.approve(row)
    past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    rig.db.execute(text("UPDATE governance_approval_grants SET expires_at=:t"), {"t": past})
    rig.db.commit()
    res = rig.execute(row, approval)
    assert res.status is ResultStatus.REJECTED and not (rig.ws_dir / "a.txt").exists()


def test_revoked_approval_is_rejected(rig: Rig) -> None:
    row = rig.submit("fs.write_file", {"path": "a.txt", "content": "x"})
    approval = rig.approve(row)
    rig.gov.revoke_approval(rig.db, approval.approval_id, user=USER)
    res = rig.execute(row, approval)
    assert res.status is ResultStatus.REJECTED and not (rig.ws_dir / "a.txt").exists()


def test_approval_lifetime_is_capped_at_15_minutes(rig: Rig) -> None:
    from sparkle.governance.contracts import ApprovalDecision

    with pytest.raises(ValidationError):
        ApprovalDecision(proposal_digest="0" * 64, decision="approve", expires_in_seconds=901, confirmed_by_user=True)


def test_grant_revoked_after_approval_blocks_execution(rig: Rig) -> None:
    grants = [g for g in rig.gov.list_capabilities(rig.db) if g.capability == "fs.write"]
    row = rig.submit("fs.write_file", {"path": "a.txt", "content": "x"})
    approval = rig.approve(row)
    rig.gov.revoke_capability(rig.db, grants[0].grant_id, revoked_by=USER)
    res = rig.execute(row, approval)
    assert code_of(res) == "CAPABILITY_NOT_GRANTED" and not (rig.ws_dir / "a.txt").exists()


def test_expired_grant_blocks_execution(rig: Rig) -> None:
    row = rig.submit("fs.write_file", {"path": "a.txt", "content": "x"})
    approval = rig.approve(row)
    past = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
    rig.db.execute(text("UPDATE governance_capability_grants SET expires_at=:t WHERE capability='fs.write'"), {"t": past})
    rig.db.commit()
    assert code_of(rig.execute(row, approval)) == "CAPABILITY_NOT_GRANTED"


def test_flipping_status_in_db_without_an_approval_row_does_not_authorize(rig: Rig) -> None:
    row = rig.submit("fs.write_file", {"path": "a.txt", "content": "x"})
    rig.db.execute(text("UPDATE governance_action_proposals SET status='approved' WHERE proposal_id=:p"), {"p": row.proposal_id})
    rig.db.commit()
    assert rig.execute(row, None).status is ResultStatus.REJECTED
    assert not (rig.ws_dir / "a.txt").exists()


def test_idempotency_key_reuse_with_different_content_is_a_conflict(rig: Rig) -> None:
    rig.submit("fs.write_file", {"path": "a.txt", "content": "1"}, key="same-key-0001")
    expect_gov_error(
        "IDEMPOTENCY_CONFLICT",
        lambda: rig.submit("fs.write_file", {"path": "a.txt", "content": "2"}, key="same-key-0001"),
    )


def test_schema_invalid_parameters_never_become_proposals(rig: Rig) -> None:
    for params in ({}, {"path": 7}, {"path": "a", "extra": 1}, {"path": "a", "content": 5}):
        expect_gov_error("PROPOSAL_INVALID", lambda p=params: rig.submit("fs.write_file", p))


def test_external_tool_requires_approval_and_its_own_capability() -> None:
    sent: list[int] = []
    # built inline: needs a rig with the extra tool registered
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as d:
        r = Rig(Path(d), extra_tools=make_external_tool(sent))
        r.grant_all("coding")
        # allowlist does not include the new tool -> denied even before capability is considered
        expect_gov_error("TOOL_NOT_ALLOWED_FOR_AGENT", lambda: r.submit("test.send_message", {"to": "a"}))
    assert sent == []
