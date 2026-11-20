from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from sparkle.common.types import Actor
from sparkle.db.base import Base
from sparkle.db.session import get_db
from sparkle.execution.contracts import ActionProposal
from sparkle.governance.bootstrap import build_tool_registry, get_governance_service
from sparkle.governance.models import ActionProposalRow, ApprovalGrantRow, GovernanceAuditEvent
from sparkle.governance.service import GovernanceService
from sparkle.main import app

ORIGIN = "http://127.0.0.1:5173"


@pytest.fixture
def governance_client() -> Generator[tuple[TestClient, sessionmaker], None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TRIGGER governance_audit_no_update BEFORE UPDATE ON governance_audit_events "
                "BEGIN SELECT RAISE(ABORT, 'governance audit is append-only'); END"
            )
        )
        connection.execute(
            text(
                "CREATE TRIGGER governance_audit_no_delete BEFORE DELETE ON governance_audit_events "
                "BEGIN SELECT RAISE(ABORT, 'governance audit is append-only'); END"
            )
        )
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    service = GovernanceService(factory, build_tool_registry())

    def override_db() -> Generator[Session, None, None]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_governance_service] = lambda: service
    try:
        client = TestClient(app)
        token = client.get("/api/v1/session", headers={"Origin": ORIGIN}).json()["access_token"]
        headers = {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}
        client.headers.update(headers)
        yield client, factory
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_governance_service, None)
        engine.dispose()


def _delete_payload(**overrides):
    return {
        "action_type": "delete_file",
        "adapter": "fs.delete",
        "parameters": {"path": "reports/old.txt"},
        "rationale_summary": "Remove an obsolete report after user review.",
        "expected_side_effects": ["The selected workspace file is removed."],
        "reversible": False,
        "idempotency_key": "delete-report-0001",
        "workspace_id": "workspace-main",
        **overrides,
    }


def test_user_action_proposal_requires_digest_bound_approval_and_can_be_revoked(governance_client):
    client, factory = governance_client
    created = client.post("/api/v1/governance/proposals", json=_delete_payload())
    assert created.status_code == 201, created.text
    proposal = created.json()
    assert proposal["actor_kind"] == "user"
    assert proposal["actor_id"] == "local"
    assert proposal["risk_class"] == "high"
    assert proposal["requires_approval"] is True
    assert proposal["status"] == "pending_approval"

    with factory() as db:
        proposal_row = db.get(ActionProposalRow, proposal["proposal_id"])
        proposal_object = ActionProposal.model_validate_json(proposal_row.payload_json)
    service = GovernanceService(factory, build_tool_registry())
    spec = build_tool_registry().get("fs.delete").spec
    denied = service.decide(proposal_object, spec, proposal["proposal_digest"], None)
    assert denied.allowed is False and denied.code == "APPROVAL_REQUIRED"

    mismatch = client.post(
        f"/api/v1/governance/proposals/{proposal['proposal_id']}/decision",
        json={
            "proposal_digest": "0" * 64,
            "decision": "approve",
            "confirmed_by_user": True,
        },
    )
    assert mismatch.status_code == 409

    approved = client.post(
        f"/api/v1/governance/proposals/{proposal['proposal_id']}/decision",
        json={
            "proposal_digest": proposal["proposal_digest"],
            "decision": "approve",
            "expires_in_seconds": 120,
            "confirmed_by_user": True,
        },
    )
    assert approved.status_code == 200, approved.text
    approval = approved.json()["approval"]
    assert approval["granted_by"] == "user:local"
    assert approved.json()["proposal"]["status"] == "approved"

    allowed = service.decide(
        proposal_object, spec, proposal["proposal_digest"], approval["approval_id"]
    )
    assert allowed.allowed is True
    assert allowed.code == "ALLOWED_WITH_APPROVAL"

    revoked = client.delete(f"/api/v1/governance/approvals/{approval['approval_id']}")
    assert revoked.status_code == 204
    after_revoke = service.decide(
        proposal_object, spec, proposal["proposal_digest"], approval["approval_id"]
    )
    assert after_revoke.allowed is False
    assert after_revoke.code == "APPROVAL_REQUIRED"

    current = client.get(f"/api/v1/governance/proposals/{proposal['proposal_id']}")
    assert current.status_code == 200
    assert current.json()["status"] == "pending_approval"


def test_capability_grants_are_registered_agent_only_expiring_and_revocable(
    governance_client, monkeypatch
):
    client, factory = governance_client
    unknown_agent = client.post(
        "/api/v1/governance/capability-grants",
        json={
            "actor_kind": "agent",
            "actor_id": "unregistered",
            "capability": "fs.read",
            "confirmed_by_user": True,
        },
    )
    assert unknown_agent.status_code == 422

    unknown_capability = client.post(
        "/api/v1/governance/capability-grants",
        json={
            "actor_kind": "agent",
            "actor_id": "coding",
            "capability": "root.shell",
            "confirmed_by_user": True,
        },
    )
    assert unknown_capability.status_code == 422

    expires = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    created = client.post(
        "/api/v1/governance/capability-grants",
        json={
            "actor_kind": "agent",
            "actor_id": "coding",
            "capability": "fs.read",
            "reason": "Allow scoped workspace writes for a reviewed task.",
            "expires_at": expires,
            "confirmed_by_user": True,
        },
    )
    assert created.status_code == 201, created.text
    grant = created.json()
    assert grant["active"] is True

    service = GovernanceService(factory, build_tool_registry())
    proposal_payload = {
        "action_type": "read_file",
        "adapter": "fs.read_file",
        "parameters": {"path": "reports/new.txt"},
        "idempotency_key": "agent-read-0001",
        "workspace_id": "workspace-main",
    }
    from sparkle.orchestration.agents import AgentManifest, AgentRegistry

    original_get = AgentRegistry.get

    def allowed_agent_get(registry, requested_id):
        manifest = original_get(registry, requested_id)
        if requested_id == "coding":
            return AgentManifest(
                id=manifest.id,
                name=manifest.name,
                version=manifest.version,
                description=manifest.description,
                capabilities=manifest.capabilities,
                max_concurrency=manifest.max_concurrency,
                max_delegation_depth=manifest.max_delegation_depth,
                allowed_tools=("fs.read_file",),
                requires_governance=True,
            )
        return manifest

    monkeypatch.setattr(AgentRegistry, "get", allowed_agent_get)
    from sparkle.governance.contracts import ActionProposalCreate

    with factory() as db:
        record = service.submit_proposal(
            db, ActionProposalCreate(**proposal_payload), actor=Actor.agent("coding")
        )
        proposal = ActionProposal.model_validate_json(record.payload_json)
        spec = build_tool_registry().get("fs.read_file").spec
        allowed = service.decide(proposal, spec, record.proposal_digest, None)
        assert allowed.allowed is True

    revoked = client.delete(f"/api/v1/governance/capability-grants/{grant['grant_id']}")
    assert revoked.status_code == 204
    with factory() as db:
        denied = service.decide(proposal, spec, record.proposal_digest, None)
        assert denied.allowed is False
        assert denied.code == "CAPABILITY_NOT_GRANTED"


def test_governance_audit_contains_metadata_not_action_parameter_values(governance_client):
    client, factory = governance_client
    secret_value = "SENSITIVE-PRIVATE-PATH-DO-NOT-AUDIT"
    response = client.post(
        "/api/v1/governance/proposals",
        json=_delete_payload(parameters={"path": secret_value}),
    )
    assert response.status_code == 201
    events = client.get("/api/v1/governance/audit")
    assert events.status_code == 200
    assert any(event["event_type"] == "action.proposed" for event in events.json())
    assert secret_value not in events.text
    with factory() as db:
        event = db.scalar(
            select(GovernanceAuditEvent).where(GovernanceAuditEvent.event_type == "action.proposed")
        )
        assert secret_value not in event.metadata_json


def test_proposal_payload_cannot_choose_actor_and_digest_binds_action_semantics(governance_client):
    client, _ = governance_client
    forged = client.post(
        "/api/v1/governance/proposals",
        json={**_delete_payload(), "actor": {"kind": "agent", "id": "coding"}},
    )
    assert forged.status_code == 422

    proposal = ActionProposal(
        actor={"kind": "user", "id": "local"},
        action_type="delete_file",
        adapter="fs.delete",
        parameters={"path": "x.txt"},
        expected_side_effects=["delete file"],
        reversible=False,
        idempotency_key="digest-check-0001",
    )
    changed_action = proposal.model_copy(update={"action_type": "move_file"})
    changed_effect = proposal.model_copy(update={"expected_side_effects": ["send email"]})
    changed_reversibility = proposal.model_copy(update={"reversible": True})
    assert proposal.digest_for("1.0.0") != changed_action.digest_for("1.0.0")
    assert proposal.digest_for("1.0.0") != changed_effect.digest_for("1.0.0")
    assert proposal.digest_for("1.0.0") != changed_reversibility.digest_for("1.0.0")


def test_low_risk_proposal_is_ready_without_approval_but_still_registered(governance_client):
    client, factory = governance_client
    created = client.post(
        "/api/v1/governance/proposals",
        json={
            "action_type": "read_system_info",
            "adapter": "system.info",
            "parameters": {},
            "idempotency_key": "system-info-0001",
        },
    )
    assert created.status_code == 201, created.text
    proposal = created.json()
    assert proposal["status"] == "ready"
    assert proposal["requires_approval"] is False
    with factory() as db:
        row = db.get(ActionProposalRow, proposal["proposal_id"])
        action = ActionProposal.model_validate_json(row.payload_json)
    service = GovernanceService(factory, build_tool_registry())
    spec = build_tool_registry().get("system.info").spec
    decision = service.decide(action, spec, proposal["proposal_digest"], None)
    assert decision.allowed is True and decision.code == "ALLOWED"


def test_approval_expiry_returns_proposal_to_pending_review(governance_client):
    client, factory = governance_client
    created = client.post("/api/v1/governance/proposals", json=_delete_payload())
    proposal = created.json()
    approved = client.post(
        f"/api/v1/governance/proposals/{proposal['proposal_id']}/decision",
        json={
            "proposal_digest": proposal["proposal_digest"],
            "decision": "approve",
            "expires_in_seconds": 30,
            "confirmed_by_user": True,
        },
    )
    assert approved.status_code == 200
    approval_id = approved.json()["approval"]["approval_id"]
    with factory() as db:
        approval = db.get(ApprovalGrantRow, approval_id)
        approval.expires_at = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
        db.commit()

    refreshed = client.get(f"/api/v1/governance/proposals/{proposal['proposal_id']}")
    assert refreshed.status_code == 200
    assert refreshed.json()["status"] == "pending_approval"
    reapproved = client.post(
        f"/api/v1/governance/proposals/{proposal['proposal_id']}/decision",
        json={
            "proposal_digest": proposal["proposal_digest"],
            "decision": "approve",
            "confirmed_by_user": True,
        },
    )
    assert reapproved.status_code == 200
    assert reapproved.json()["approval"]["approval_id"] != approval_id


def test_proposal_expiry_is_enforced_before_approval(governance_client):
    client, factory = governance_client
    created = client.post("/api/v1/governance/proposals", json=_delete_payload())
    proposal = created.json()
    with factory() as db:
        row = db.get(ActionProposalRow, proposal["proposal_id"])
        row.expires_at = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
        db.commit()
    decision = client.post(
        f"/api/v1/governance/proposals/{proposal['proposal_id']}/decision",
        json={
            "proposal_digest": proposal["proposal_digest"],
            "decision": "approve",
            "confirmed_by_user": True,
        },
    )
    assert decision.status_code == 409
    current = client.get(f"/api/v1/governance/proposals/{proposal['proposal_id']}")
    assert current.json()["status"] == "expired"


def test_unknown_agent_cannot_submit_internal_action_proposal(governance_client):
    _, factory = governance_client
    from sparkle.governance.contracts import ActionProposalCreate

    service = GovernanceService(factory, build_tool_registry())
    with factory() as db:
        with pytest.raises(Exception) as error:
            service.submit_proposal(
                db,
                ActionProposalCreate(
                    action_type="read_system_info",
                    adapter="system.info",
                    parameters={},
                    idempotency_key="unknown-agent-0001",
                ),
                actor=Actor.agent("unregistered"),
            )
        assert getattr(error.value, "code", None) == "UNKNOWN_AGENT"


def test_agent_action_proposal_batch_rolls_back_if_any_proposal_lacks_a_capability(
    governance_client, monkeypatch
):
    _, factory = governance_client
    from dataclasses import replace
    from sparkle.governance.contracts import ActionProposalCreate, CapabilityGrantCreate
    from sparkle.orchestration.agents import AgentRegistry

    original_get = AgentRegistry.get

    def allow_two_adapters(registry, agent_id):
        manifest = original_get(registry, agent_id)
        if agent_id == "coding":
            return replace(manifest, allowed_tools=("fs.read_file", "fs.write_file"))
        return manifest

    monkeypatch.setattr(AgentRegistry, "get", allow_two_adapters)
    service = GovernanceService(factory, build_tool_registry())
    with factory() as db:
        service.grant_capability(
            db,
            CapabilityGrantCreate(
                actor_kind="agent",
                actor_id="coding",
                capability="fs.read",
                reason="test read-only capability",
                confirmed_by_user=True,
            ),
            granted_by=Actor.user("local"),
        )
        read = ActionProposalCreate(
            action_type="read_file",
            adapter="fs.read_file",
            parameters={"path": "README.md"},
            idempotency_key="atomic-agent-read-0001",
            workspace_id="workspace-test",
        )
        write = ActionProposalCreate(
            action_type="write_file",
            adapter="fs.write_file",
            parameters={"path": "note.txt", "content": "x"},
            idempotency_key="atomic-agent-write-0001",
            workspace_id="workspace-test",
        )
        with pytest.raises(Exception) as error:
            service.submit_agent_proposals(db, [read, write], agent_id="coding")
        assert getattr(error.value, "code", None) == "CAPABILITY_NOT_GRANTED"
        assert db.query(ActionProposalRow).count() == 0
        assert db.query(GovernanceAuditEvent).filter_by(event_type="action.proposed").count() == 0


def test_agent_action_proposal_requires_both_tool_allowlist_and_active_capability_grant(
    governance_client, monkeypatch
):
    _, factory = governance_client
    from sparkle.orchestration.agents import AgentManifest, AgentRegistry
    from sparkle.governance.contracts import ActionProposalCreate

    original_get = AgentRegistry.get

    def allowed_agent_get(registry, requested_id):
        manifest = original_get(registry, requested_id)
        if requested_id == "coding":
            return AgentManifest(
                id=manifest.id,
                name=manifest.name,
                version=manifest.version,
                description=manifest.description,
                capabilities=manifest.capabilities,
                allowed_tools=("fs.read_file",),
                requires_governance=True,
            )
        return manifest

    monkeypatch.setattr(AgentRegistry, "get", allowed_agent_get)
    service = GovernanceService(factory, build_tool_registry())
    payload = ActionProposalCreate(
        action_type="read_file",
        adapter="fs.read_file",
        parameters={"path": "README.md"},
        idempotency_key="agent-no-grant-001",
        workspace_id="workspace-main",
    )
    with factory() as db:
        with pytest.raises(Exception) as error:
            service.submit_proposal(db, payload, actor=Actor.agent("coding"))
        assert getattr(error.value, "code", None) == "CAPABILITY_NOT_GRANTED"


def test_action_proposal_submission_is_content_bound_idempotent(governance_client):
    client, factory = governance_client
    payload = {
        "action_type": "read_system_info",
        "adapter": "system.info",
        "parameters": {},
        "idempotency_key": "system-info-retry-0001",
    }
    first = client.post("/api/v1/governance/proposals", json=payload)
    second = client.post("/api/v1/governance/proposals", json=payload)
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["proposal_id"] == second.json()["proposal_id"]
    events = client.get("/api/v1/governance/audit").json()
    assert sum(event["event_type"] == "action.proposed" for event in events) == 1

    changed = client.post(
        "/api/v1/governance/proposals",
        json={**payload, "action_type": "inspect_system_info"},
    )
    assert changed.status_code == 409
    with factory() as db:
        assert db.query(ActionProposalRow).count() == 1


def test_governance_audit_is_append_only_at_database_boundary(governance_client):
    _, factory = governance_client
    with factory() as db:
        event = GovernanceAuditEvent(
            event_id="audit-append-only-0001",
            event_type="test.event",
            actor="user:local",
            subject_id="subject-0001",
            occurred_at=datetime.now(UTC).isoformat(),
            correlation_id=None,
            metadata_json="{}",
        )
        db.add(event)
        db.commit()
        with pytest.raises(IntegrityError):
            db.execute(
                GovernanceAuditEvent.__table__.update()
                .where(GovernanceAuditEvent.event_id == event.event_id)
                .values(event_type="tampered")
            )
            db.commit()
        db.rollback()
        with pytest.raises(IntegrityError):
            db.execute(
                GovernanceAuditEvent.__table__.delete().where(
                    GovernanceAuditEvent.event_id == event.event_id
                )
            )
            db.commit()
        db.rollback()


def test_medium_risk_workspace_write_requires_explicit_approval(governance_client):
    client, _ = governance_client
    response = client.post(
        "/api/v1/governance/proposals",
        json={
            "action_type": "write_file",
            "adapter": "fs.write_file",
            "parameters": {"path": "notes.txt", "content": "approved content"},
            "idempotency_key": "write-needs-approval-0001",
            "workspace_id": "workspace-main",
        },
    )
    assert response.status_code == 201
    assert response.json()["risk_class"] == "medium"
    assert response.json()["requires_approval"] is True
    assert response.json()["status"] == "pending_approval"


def test_governance_catalog_exposes_only_registered_agents_and_adapters(governance_client):
    client, _ = governance_client
    response = client.get("/api/v1/governance/catalog")
    assert response.status_code == 200
    catalog = response.json()
    assert len(catalog["agents"]) == 10
    adapters = {item["tool_id"]: item for item in catalog["adapters"]}
    assert adapters["fs.delete"]["risk_class"] == "high"
    assert adapters["fs.delete"]["requires_approval"] is True
    assert adapters["fs.write_file"]["risk_class"] == "medium"
    assert adapters["fs.write_file"]["requires_approval"] is True
    assert adapters["system.info"]["requires_approval"] is False


def test_governance_refuses_nonlocal_user_identity(governance_client):
    _, factory = governance_client
    from sparkle.governance.contracts import CapabilityGrantCreate
    from sparkle.governance.service import GovernanceError

    service = GovernanceService(factory, build_tool_registry())
    with factory() as db:
        with pytest.raises(GovernanceError) as error:
            service.grant_capability(
                db,
                CapabilityGrantCreate(
                    actor_kind="agent",
                    actor_id="coding",
                    capability="fs.read",
                    confirmed_by_user=True,
                ),
                granted_by=Actor.user("attacker"),
            )
        assert error.value.code == "USER_APPROVAL_REQUIRED"


def test_agent_tool_allowlist_is_an_independent_default_deny_gate(governance_client):
    _, factory = governance_client
    from sparkle.governance.contracts import ActionProposalCreate, CapabilityGrantCreate

    service = GovernanceService(factory, build_tool_registry())
    with factory() as db:
        service.grant_capability(
            db,
            CapabilityGrantCreate(
                actor_kind="agent",
                actor_id="coding",
                capability="fs.read",
                confirmed_by_user=True,
            ),
            granted_by=Actor.user("local"),
        )
        with pytest.raises(Exception) as error:
            service.submit_proposal(
                db,
                ActionProposalCreate(
                    action_type="read_file",
                    adapter="fs.read_file",
                    parameters={"path": "notes.txt"},
                    idempotency_key="agent-allowlist-deny-0001",
                    workspace_id="workspace-main",
                ),
                actor=Actor.agent("coding"),
            )
        assert getattr(error.value, "code", None) == "TOOL_NOT_ALLOWED_FOR_AGENT"


def test_persistent_governance_port_gates_real_execution_until_user_approval(
    governance_client, tmp_path
):
    import asyncio

    from sparkle.execution.audit import NullAudit
    from sparkle.execution.bootstrap import build_default_engine
    from sparkle.execution.sandbox import UnavailableSandbox
    from sparkle.execution.workspace import Workspace

    client, factory = governance_client
    workspace_root = tmp_path / "approved-workspace"
    workspace_root.mkdir()
    target = workspace_root / "delete-after-approval.txt"
    target.write_text("must remain until approval", encoding="utf-8")

    created = client.post(
        "/api/v1/governance/proposals",
        json={
            "action_type": "delete_file",
            "adapter": "fs.delete",
            "parameters": {"path": "delete-after-approval.txt"},
            "idempotency_key": "execution-gate-delete-0001",
            "workspace_id": "workspace-main",
            "expected_side_effects": ["Delete one file in the approved workspace."],
            "reversible": False,
        },
    )
    assert created.status_code == 201, created.text
    proposal_data = created.json()
    with factory() as db:
        row = db.get(ActionProposalRow, proposal_data["proposal_id"])
        proposal = ActionProposal.model_validate_json(row.payload_json)

    service = GovernanceService(factory, build_tool_registry())
    engine = build_default_engine(
        data_dir=tmp_path / "execution-data",
        governance=service,
        workspaces={"workspace-main": Workspace(workspace_root, "workspace-main")},
        audit=NullAudit(),
        sandbox=UnavailableSandbox(),
    )
    try:
        denied = asyncio.run(engine.execute(proposal))
        assert denied.state.value == "REJECTED"
        assert denied.error is not None and denied.error.code == "APPROVAL_REQUIRED"
        assert target.exists(), "the unapproved action must not mutate the workspace"

        approved = client.post(
            "/api/v1/governance/proposals/" + proposal_data["proposal_id"] + "/decision",
            json={
                "proposal_digest": proposal_data["proposal_digest"],
                "decision": "approve",
                "expires_in_seconds": 300,
                "confirmed_by_user": True,
            },
        )
        assert approved.status_code == 200, approved.text
        approval_id = approved.json()["approval"]["approval_id"]
        executed = asyncio.run(
            engine.execute(proposal, approval_id=__import__("uuid").UUID(approval_id))
        )
        assert executed.state.value == "SUCCEEDED"
        assert executed.data == {"path": "delete-after-approval.txt", "deleted": True}
        assert not target.exists()
    finally:
        asyncio.run(engine.shutdown())
        engine.journal.close()


def test_workspace_registration_is_explicit_scoped_and_revocable(governance_client, tmp_path):
    client, _ = governance_client
    workspace_root = tmp_path / "prem-projects"
    workspace_root.mkdir()
    created = client.post(
        "/api/v1/governance/workspaces",
        json={
            "name": "Prem Projects",
            "root_path": str(workspace_root),
            "confirmed_by_user": True,
        },
    )
    assert created.status_code == 201, created.text
    workspace = created.json()
    assert workspace["status"] == "active"
    assert workspace["root_path"] == str(workspace_root.resolve())

    listing = client.get("/api/v1/governance/workspaces")
    assert listing.status_code == 200
    assert listing.json()[0]["workspace_id"] == workspace["workspace_id"]

    disabled = client.delete("/api/v1/governance/workspaces/" + workspace["workspace_id"])
    assert disabled.status_code == 204
    assert client.get("/api/v1/governance/workspaces").json()[0]["status"] == "disabled"

    reenabled = client.post(
        "/api/v1/governance/workspaces",
        json={
            "name": "Prem Projects Reapproved",
            "root_path": str(workspace_root),
            "confirmed_by_user": True,
        },
    )
    assert reenabled.status_code == 201
    assert reenabled.json()["workspace_id"] == workspace["workspace_id"]
    assert reenabled.json()["status"] == "active"


def test_workspace_registration_rejects_system_and_secret_roots(governance_client, tmp_path):
    client, _ = governance_client
    system_root = client.post(
        "/api/v1/governance/workspaces",
        json={"name": "System", "root_path": "/etc/ssh", "confirmed_by_user": True},
    )
    assert system_root.status_code == 422

    protected = tmp_path / ".ssh"
    protected.mkdir()
    secret_root = client.post(
        "/api/v1/governance/workspaces",
        json={"name": "Secrets", "root_path": str(protected), "confirmed_by_user": True},
    )
    assert secret_root.status_code == 422

    protected_config = tmp_path / ".config"
    protected_config.mkdir()
    config_root = client.post(
        "/api/v1/governance/workspaces",
        json={"name": "Config", "root_path": str(protected_config), "confirmed_by_user": True},
    )
    assert config_root.status_code == 422


def test_execution_api_requires_user_approval_and_replays_completed_action(
    governance_client, tmp_path
):
    import asyncio

    from sparkle.execution.audit import NullAudit
    from sparkle.execution.bootstrap import build_default_engine
    from sparkle.execution.sandbox import UnavailableSandbox
    from sparkle.execution.workspace import Workspace
    from sparkle.execution.bootstrap import get_execution_engine

    client, factory = governance_client
    service = GovernanceService(factory, build_tool_registry())
    workspace_root = tmp_path / "exec-workspace"
    workspace_root.mkdir()
    target = workspace_root / "remove-me.txt"
    target.write_text("protected until approved", encoding="utf-8")

    workspace_response = client.post(
        "/api/v1/governance/workspaces",
        json={
            "name": "Execution Test Workspace",
            "root_path": str(workspace_root),
            "confirmed_by_user": True,
        },
    )
    assert workspace_response.status_code == 201, workspace_response.text
    workspace_id = workspace_response.json()["workspace_id"]

    engine = build_default_engine(
        data_dir=tmp_path / "execution-journal",
        governance=service,
        registry=build_tool_registry(),
        workspaces={workspace_id: Workspace(workspace_root, workspace_id)},
        audit=NullAudit(),
        sandbox=UnavailableSandbox(),
    )
    app.dependency_overrides[get_execution_engine] = lambda: engine
    try:
        proposal_response = client.post(
            "/api/v1/governance/proposals",
            json={
                "action_type": "delete_file",
                "adapter": "fs.delete",
                "parameters": {"path": "remove-me.txt"},
                "idempotency_key": "execution-api-delete-0001",
                "workspace_id": workspace_id,
                "expected_side_effects": ["Delete the selected file."],
                "reversible": False,
            },
        )
        assert proposal_response.status_code == 201
        proposal = proposal_response.json()

        unapproved = client.post(
            "/api/v1/execution/proposals/" + proposal["proposal_id"] + "/execute",
            json={"confirmed_by_user": True},
        )
        assert unapproved.status_code == 409
        assert target.exists()

        approved = client.post(
            "/api/v1/governance/proposals/" + proposal["proposal_id"] + "/decision",
            json={
                "proposal_digest": proposal["proposal_digest"],
                "decision": "approve",
                "confirmed_by_user": True,
            },
        )
        assert approved.status_code == 200

        disabled = client.delete("/api/v1/governance/workspaces/" + workspace_id)
        assert disabled.status_code == 204
        blocked_workspace = client.post(
            "/api/v1/execution/proposals/" + proposal["proposal_id"] + "/execute",
            json={"confirmed_by_user": True},
        )
        assert blocked_workspace.status_code == 200
        assert blocked_workspace.json()["state"] == "REJECTED"
        assert blocked_workspace.json()["error"]["code"] == "WORKSPACE_NOT_APPROVED"
        assert target.exists(), "disabled workspaces must not be mutated"

        reenabled = client.post(
            "/api/v1/governance/workspaces",
            json={
                "name": "Execution Test Workspace",
                "root_path": str(workspace_root),
                "confirmed_by_user": True,
            },
        )
        assert reenabled.status_code == 201

        executed = client.post(
            "/api/v1/execution/proposals/" + proposal["proposal_id"] + "/execute",
            json={"confirmed_by_user": True},
        )
        assert executed.status_code == 200, executed.text
        assert executed.json()["state"] == "SUCCEEDED"
        assert target.exists() is False

        replay = client.post(
            "/api/v1/execution/proposals/" + proposal["proposal_id"] + "/execute",
            json={"confirmed_by_user": True},
        )
        assert replay.status_code == 200
        assert replay.json()["state"] == "SUCCEEDED"
        assert replay.json()["replayed"] is True
        assert (
            client.get("/api/v1/governance/proposals/" + proposal["proposal_id"]).json()["status"]
            == "executed"
        )
    finally:
        app.dependency_overrides.pop(get_execution_engine, None)
        asyncio.run(engine.shutdown())
        engine.journal.close()


def test_execution_api_recovers_success_before_expired_approval_check(governance_client, tmp_path):
    import asyncio
    from uuid import UUID

    from sparkle.execution.audit import NullAudit
    from sparkle.execution.bootstrap import build_default_engine, get_execution_engine
    from sparkle.execution.sandbox import UnavailableSandbox
    from sparkle.execution.workspace import Workspace

    client, factory = governance_client
    service = GovernanceService(factory, build_tool_registry())
    root = tmp_path / "crash-recovery-workspace"
    root.mkdir()
    target = root / "committed-before-crash.txt"
    target.write_text("already executed", encoding="utf-8")
    workspace_response = client.post(
        "/api/v1/governance/workspaces",
        json={"name": "Recovery Workspace", "root_path": str(root), "confirmed_by_user": True},
    )
    workspace_id = workspace_response.json()["workspace_id"]
    engine = build_default_engine(
        data_dir=tmp_path / "recovery-journal",
        governance=service,
        registry=build_tool_registry(),
        workspaces={workspace_id: Workspace(root, workspace_id)},
        audit=NullAudit(),
        sandbox=UnavailableSandbox(),
    )
    app.dependency_overrides[get_execution_engine] = lambda: engine
    try:
        created = client.post(
            "/api/v1/governance/proposals",
            json={
                "action_type": "delete_file",
                "adapter": "fs.delete",
                "parameters": {"path": target.name},
                "idempotency_key": "crash-recovery-delete-0001",
                "workspace_id": workspace_id,
                "reversible": False,
            },
        )
        proposal_data = created.json()
        approved = client.post(
            "/api/v1/governance/proposals/" + proposal_data["proposal_id"] + "/decision",
            json={
                "proposal_digest": proposal_data["proposal_digest"],
                "decision": "approve",
                "confirmed_by_user": True,
            },
        )
        approval_id = UUID(approved.json()["approval"]["approval_id"])
        with factory() as db:
            proposal_row = db.get(ActionProposalRow, proposal_data["proposal_id"])
            proposal = ActionProposal.model_validate_json(proposal_row.payload_json)

        # Simulate process termination after the execution journal commits, before
        # Governance can mark the proposal executed.
        completed = asyncio.run(engine.execute(proposal, approval_id=approval_id))
        assert completed.state.value == "SUCCEEDED"
        assert not target.exists()
        with factory() as db:
            approval = db.get(ApprovalGrantRow, str(approval_id))
            approval.expires_at = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
            db.commit()

        recovered = client.post(
            "/api/v1/execution/proposals/" + proposal_data["proposal_id"] + "/execute",
            json={"confirmed_by_user": True},
        )
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["state"] == "SUCCEEDED"
        assert recovered.json()["replayed"] is True
        assert not target.exists()
        assert (
            client.get("/api/v1/governance/proposals/" + proposal_data["proposal_id"]).json()[
                "status"
            ]
            == "executed"
        )
    finally:
        app.dependency_overrides.pop(get_execution_engine, None)
        asyncio.run(engine.shutdown())
        engine.journal.close()


def test_execution_api_rejects_workspace_root_symlink_redirection(governance_client, tmp_path):
    import asyncio

    from sparkle.execution.audit import NullAudit
    from sparkle.execution.bootstrap import build_default_engine, get_execution_engine
    from sparkle.execution.sandbox import UnavailableSandbox
    from sparkle.execution.workspace import Workspace

    client, factory = governance_client
    service = GovernanceService(factory, build_tool_registry())
    approved_root = tmp_path / "approved-root"
    approved_root.mkdir()
    target = approved_root / "must-not-delete.txt"
    target.write_text("sensitive target", encoding="utf-8")
    outside_root = tmp_path / "outside-root"
    outside_root.mkdir()
    outside_target = outside_root / "must-not-delete.txt"
    outside_target.write_text("outside the originally approved root", encoding="utf-8")

    created_workspace = client.post(
        "/api/v1/governance/workspaces",
        json={"name": "Symlink Test", "root_path": str(approved_root), "confirmed_by_user": True},
    )
    workspace_id = created_workspace.json()["workspace_id"]
    engine = build_default_engine(
        data_dir=tmp_path / "symlink-journal",
        governance=service,
        registry=build_tool_registry(),
        workspaces={workspace_id: Workspace(approved_root, workspace_id)},
        audit=NullAudit(),
        sandbox=UnavailableSandbox(),
    )
    app.dependency_overrides[get_execution_engine] = lambda: engine
    try:
        created = client.post(
            "/api/v1/governance/proposals",
            json={
                "action_type": "delete_file",
                "adapter": "fs.delete",
                "parameters": {"path": "must-not-delete.txt"},
                "idempotency_key": "symlink-redirection-delete-0001",
                "workspace_id": workspace_id,
                "reversible": False,
            },
        )
        proposal = created.json()
        approved = client.post(
            "/api/v1/governance/proposals/" + proposal["proposal_id"] + "/decision",
            json={
                "proposal_digest": proposal["proposal_digest"],
                "decision": "approve",
                "confirmed_by_user": True,
            },
        )
        assert approved.status_code == 200

        approved_root.rename(tmp_path / "approved-root-original")
        approved_root.symlink_to(outside_root, target_is_directory=True)
        blocked = client.post(
            "/api/v1/execution/proposals/" + proposal["proposal_id"] + "/execute",
            json={"confirmed_by_user": True},
        )
        assert blocked.status_code == 200
        assert blocked.json()["state"] == "REJECTED"
        assert blocked.json()["error"]["code"] == "WORKSPACE_NOT_APPROVED"
        assert outside_target.read_text(encoding="utf-8") == "outside the originally approved root"
    finally:
        app.dependency_overrides.pop(get_execution_engine, None)
        asyncio.run(engine.shutdown())
        engine.journal.close()
