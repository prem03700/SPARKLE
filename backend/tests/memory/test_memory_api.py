from __future__ import annotations

from collections.abc import Generator
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from sparkle.db.session import get_db
from sparkle.main import app
from sparkle.memory.models import MemoryProvenance, MemoryRow, MemoryVersion
from sparkle.conversations.models import ConversationMessage


ORIGIN = "http://127.0.0.1:5173"


def make_client(session_factory):
    def override_db() -> Generator[Session, None, None]:
        with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    client = TestClient(app)
    token = client.get("/api/v1/session", headers={"Origin": ORIGIN}).json()["access_token"]
    headers = {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}
    return client, headers


def cleanup() -> None:
    app.dependency_overrides.pop(get_db, None)


def create_profile_and_grant_memory(client, headers) -> None:
    profile = client.post(
        "/api/v1/identity/profile",
        headers=headers,
        json={"display_name": "Memory Test User"},
    )
    assert profile.status_code == 201
    consent = client.post(
        "/api/v1/identity/consents",
        headers=headers,
        json={
            "purpose": "memory_persistence",
            "scope": "local",
            "decision": "granted",
            "confirmed_by_user": True,
        },
    )
    assert consent.status_code == 201


def test_memory_requires_consent_and_user_approval_before_retrieval(session_factory) -> None:
    client, headers = make_client(session_factory)
    try:
        no_profile = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={"content": "I prefer concise answers."},
        )
        assert no_profile.status_code == 403

        profile = client.post(
            "/api/v1/identity/profile",
            headers=headers,
            json={"display_name": "Memory Test User"},
        )
        assert profile.status_code == 201
        no_consent = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={"content": "I prefer concise answers."},
        )
        assert no_consent.status_code == 403

        consent = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "memory_persistence",
                "scope": "local",
                "decision": "granted",
                "confirmed_by_user": True,
            },
        )
        assert consent.status_code == 201

        proposed = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={
                "content": "I prefer concise technical explanations.",
                "category": "procedural",
                "slot": "response.style",
                "sensitivity": "personal",
            },
        )
        assert proposed.status_code == 201
        memory_id = proposed.json()["memory_id"]
        assert proposed.json()["status"] == "proposed"
        assert client.get("/api/v1/memory", headers=headers).json() == []
        assert len(client.get("/api/v1/memory/proposals", headers=headers).json()) == 1
        assert client.get(
            "/api/v1/memory/search?q=concise", headers=headers
        ).json() == []

        approved = client.post(
            f"/api/v1/memory/{memory_id}/approve", headers=headers
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "active"
        results = client.get(
            "/api/v1/memory/search?q=concise+technical", headers=headers
        )
        assert results.status_code == 200
        assert len(results.json()) == 1
        assert results.json()[0]["memory"]["memory_id"] == memory_id

        detail = client.get(f"/api/v1/memory/{memory_id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["provenance"][0]["source_type"] == "user_statement"
        assert detail.json()["provenance"][0]["excerpt"].startswith("I prefer concise")
        assert client.post(
            f"/api/v1/memory/{memory_id}/approve", headers=headers
        ).status_code == 409
    finally:
        cleanup()


def test_memory_purge_removes_content_provenance_and_search_index_even_after_consent_revoked(
    session_factory,
) -> None:
    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        proposed = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={"content": "Private phrase cobalt lighthouse", "sensitivity": "sensitive"},
        )
        assert proposed.status_code == 201
        memory_id = proposed.json()["memory_id"]
        assert client.post(
            f"/api/v1/memory/{memory_id}/approve", headers=headers
        ).status_code == 200

        revoke = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "memory_persistence",
                "scope": "local",
                "decision": "revoked",
                "confirmed_by_user": True,
            },
        )
        assert revoke.status_code == 201

        # Consent revocation blocks new writes, but does not block the user's access or deletion.
        blocked = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={"content": "Another memory"},
        )
        assert blocked.status_code == 403
        assert len(client.get("/api/v1/memory", headers=headers).json()) == 1
        deleted = client.delete(f"/api/v1/memory/{memory_id}", headers=headers)
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/memory/{memory_id}", headers=headers).status_code == 404
        assert client.get(
            "/api/v1/memory/search?q=cobalt", headers=headers
        ).json() == []

        with session_factory() as db:
            row = db.scalar(select(MemoryRow).where(MemoryRow.memory_id == memory_id))
            version = db.scalar(
                select(MemoryVersion).where(MemoryVersion.memory_id == memory_id)
            )
            provenance = db.scalar(
                select(MemoryProvenance).where(MemoryProvenance.memory_id == memory_id)
            )
            assert row is not None and row.status == "deleted"
            assert version is not None and version.content is None and version.content_hash is None
            assert provenance is not None and provenance.excerpt is None
            indexed = db.execute(
                text(
                    "SELECT count(*) FROM mem_fts WHERE mem_fts MATCH :q"
                ),
                {"q": '"cobalt"'},
            ).scalar_one()
            assert indexed == 0
    finally:
        cleanup()


def test_revoked_memory_consent_blocks_approval_but_allows_rejection(session_factory) -> None:
    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        proposed = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={"content": "A preference awaiting review."},
        )
        assert proposed.status_code == 201
        memory_id = proposed.json()["memory_id"]

        revoke = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "memory_persistence",
                "scope": "local",
                "decision": "revoked",
                "confirmed_by_user": True,
            },
        )
        assert revoke.status_code == 201
        assert client.post(
            f"/api/v1/memory/{memory_id}/approve", headers=headers
        ).status_code == 403
        rejected = client.post(
            f"/api/v1/memory/{memory_id}/reject", headers=headers
        )
        assert rejected.status_code == 204
        rows = client.get("/api/v1/memory?status=rejected", headers=headers)
        assert rows.status_code == 200
        assert rows.json()[0]["memory_id"] == memory_id
    finally:
        cleanup()


def test_conversation_memory_proposal_requires_a_real_assistant_message(session_factory) -> None:
    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        conversation = client.post(
            "/api/v1/conversations", headers=headers, json={"title": "Memory source test"}
        )
        assert conversation.status_code == 201
        conversation_id = conversation.json()["conversation_id"]

        assistant_id = str(uuid4())
        user_id = str(uuid4())
        with session_factory() as db:
            db.add_all(
                [
                    ConversationMessage(
                        message_id=assistant_id,
                        conversation_id=conversation_id,
                        role="assistant",
                        content="The original assistant response contains a testable fact.",
                        status="complete",
                        model_id="test-model",
                        created_at="2026-11-17T12:00:00.000000+00:00",
                    ),
                    ConversationMessage(
                        message_id=user_id,
                        conversation_id=conversation_id,
                        role="user",
                        content="A user question, not an assistant answer.",
                        status="complete",
                        model_id=None,
                        created_at="2026-11-17T12:00:01.000000+00:00",
                    ),
                ]
            )
            db.commit()

        invalid = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={
                "content": "An invented source reference.",
                "source_type": "conversation",
                "source_ref": str(uuid4()),
            },
        )
        assert invalid.status_code == 422

        user_source = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={
                "content": "Treat a user question as a memory source.",
                "source_type": "conversation",
                "source_ref": user_id,
            },
        )
        assert user_source.status_code == 422

        proposal = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={
                "content": "A user-reviewed summary of the assistant answer.",
                "source_type": "conversation",
                "source_ref": assistant_id,
            },
        )
        assert proposal.status_code == 201
        detail = client.get(
            "/api/v1/memory/" + proposal.json()["memory_id"], headers=headers
        )
        provenance = detail.json()["provenance"][0]
        assert provenance["source_type"] == "conversation"
        assert provenance["source_ref"] == assistant_id
        assert provenance["excerpt"].startswith("The original assistant response")
    finally:
        cleanup()


def test_agent_memory_grants_are_explicit_scoped_and_revocable(session_factory) -> None:
    from sparkle.memory.grants import agent_memory_grants
    from sparkle.memory.errors import MemoryForbidden

    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        # Registered agent is not implicitly trusted.
        with session_factory() as db:
            try:
                agent_memory_grants.read(
                    db, agent_id="research", scope="personal", query="robotics"
                )
                raise AssertionError("agent without grant must be denied")
            except MemoryForbidden:
                pass

        proposal = client.post(
            "/api/v1/memory/proposals",
            headers=headers,
            json={
                "content": "The user is researching robotics systems.",
                "category": "semantic",
                "scope": "personal",
                "sensitivity": "normal",
            },
        )
        assert proposal.status_code == 201
        memory_id = proposal.json()["memory_id"]
        assert client.post(f"/api/v1/memory/{memory_id}/approve", headers=headers).status_code == 200

        grant_response = client.post(
            "/api/v1/memory/agent-grants",
            headers=headers,
            json={
                "agent_id": "research",
                "scope": "personal",
                "categories": ["semantic"],
                "max_sensitivity": "normal",
                "can_read": True,
                "can_propose": False,
            },
        )
        assert grant_response.status_code == 201, grant_response.text
        grant_id = grant_response.json()["grant_id"]

        with session_factory() as db:
            results = agent_memory_grants.read(
                db, agent_id="research", scope="personal", query="robotics"
            )
            assert [item.memory_id for item in results] == [memory_id]
            try:
                agent_memory_grants.authorize_proposal(
                    db, agent_id="research", scope="personal",
                    category=__import__("sparkle.memory.types", fromlist=["MemoryCategory"]).MemoryCategory.SEMANTIC,
                    sensitivity=__import__("sparkle.common.types", fromlist=["Sensitivity"]).Sensitivity.NORMAL,
                )
                raise AssertionError("proposal must be denied by a read-only grant")
            except MemoryForbidden:
                pass

        assert client.delete(
            f"/api/v1/memory/agent-grants/{grant_id}", headers=headers
        ).status_code == 204
        with session_factory() as db:
            try:
                agent_memory_grants.read(
                    db, agent_id="research", scope="personal", query="robotics"
                )
                raise AssertionError("revoked grant must be denied")
            except MemoryForbidden:
                pass
    finally:
        cleanup()


def test_agent_grant_rejects_unknown_agent_and_requires_memory_consent(session_factory) -> None:
    client, headers = make_client(session_factory)
    try:
        client.post(
            "/api/v1/identity/profile",
            headers=headers,
            json={"display_name": "Grant Test"},
        )
        missing_consent = client.post(
            "/api/v1/memory/agent-grants",
            headers=headers,
            json={
                "agent_id": "research", "categories": ["semantic"],
                "can_read": True, "can_propose": False,
            },
        )
        assert missing_consent.status_code == 403

        consent = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "memory_persistence", "scope": "local",
                "decision": "granted", "confirmed_by_user": True,
            },
        )
        assert consent.status_code == 201
        unknown = client.post(
            "/api/v1/memory/agent-grants",
            headers=headers,
            json={
                "agent_id": "made_up_agent", "categories": ["semantic"],
                "can_read": True, "can_propose": False,
            },
        )
        assert unknown.status_code == 422
    finally:
        cleanup()



def test_agent_grant_list_and_revoke_remain_available_after_consent_revocation(session_factory) -> None:
    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        created = client.post(
            "/api/v1/memory/agent-grants",
            headers=headers,
            json={
                "agent_id": "research",
                "scope": "personal",
                "categories": ["semantic"],
                "max_sensitivity": "normal",
                "can_read": True,
                "can_propose": False,
            },
        )
        assert created.status_code == 201
        grant_id = created.json()["grant_id"]
        assert client.get("/api/v1/memory/agent-grants", headers=headers).json()[0]["grant_id"] == grant_id

        revoke_consent = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "memory_persistence",
                "scope": "local",
                "decision": "revoked",
                "confirmed_by_user": True,
            },
        )
        assert revoke_consent.status_code == 201
        assert client.get("/api/v1/memory/agent-grants", headers=headers).status_code == 200
        assert client.delete(
            f"/api/v1/memory/agent-grants/{grant_id}", headers=headers
        ).status_code == 204
    finally:
        cleanup()


def test_agent_memory_read_filters_scope_category_and_sensitivity_and_audits_access(session_factory) -> None:
    from sparkle.memory.grants import agent_memory_grants
    from sparkle.memory.models import MemoryAudit

    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        created_ids = {}
        fixtures = [
            ("allowed", "personal", "semantic", "normal"),
            ("sensitive", "personal", "identity", "sensitive"),
            ("other-scope", "work", "semantic", "normal"),
        ]
        for key, scope, category, sensitivity in fixtures:
            response = client.post(
                "/api/v1/memory/proposals",
                headers=headers,
                json={
                    "content": "Robotics memory filter fixture " + key,
                    "scope": scope,
                    "category": category,
                    "sensitivity": sensitivity,
                },
            )
            assert response.status_code == 201, response.text
            memory_id = response.json()["memory_id"]
            assert client.post(
                f"/api/v1/memory/{memory_id}/approve", headers=headers
            ).status_code == 200
            created_ids[key] = memory_id

        grant = client.post(
            "/api/v1/memory/agent-grants",
            headers=headers,
            json={
                "agent_id": "research",
                "scope": "personal",
                "categories": ["semantic"],
                "max_sensitivity": "normal",
                "can_read": True,
                "can_propose": False,
            },
        )
        assert grant.status_code == 201

        with session_factory() as db:
            results = agent_memory_grants.read(
                db, agent_id="research", scope="personal",
                query="robotics", limit=10,
            )
            assert [item.memory_id for item in results] == [created_ids["allowed"]]
            audit = db.query(MemoryAudit).filter_by(
                actor="agent:research", action="memory.agent_read",
                memory_id=created_ids["allowed"],
            ).one()
            assert grant.json()["grant_id"] in audit.detail_json
    finally:
        cleanup()


def test_agent_proposal_is_idempotent_proposed_and_requires_user_approval(session_factory) -> None:
    import pytest

    from sparkle.memory.errors import MemoryStateError
    from sparkle.memory.grants import AgentMemoryProposal, agent_memory_grants

    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        grant = client.post(
            "/api/v1/memory/agent-grants",
            headers=headers,
            json={
                "agent_id": "research", "scope": "personal",
                "categories": ["semantic"], "max_sensitivity": "personal",
                "can_read": False, "can_propose": True,
            },
        )
        assert grant.status_code == 201

        payload = AgentMemoryProposal(
            content="The research task identified a robotics calibration risk.",
            category="semantic",
            sensitivity="normal",
            confidence=0.82,
        )
        with session_factory() as db:
            first = agent_memory_grants.propose(
                db, agent_id="research", task_id="task-proposal-001",
                scope="personal", payload=payload, proposal_index=0,
            )
            second = agent_memory_grants.propose(
                db, agent_id="research", task_id="task-proposal-001",
                scope="personal", payload=payload, proposal_index=0,
            )
            assert first.memory_id == second.memory_id
            assert first.status == "proposed"

            with pytest.raises(MemoryStateError, match="idempotency"):
                agent_memory_grants.propose(
                    db,
                    agent_id="research",
                    task_id="task-proposal-001",
                    scope="personal",
                    payload=AgentMemoryProposal(
                        content="A different claim from a retried task.",
                        category="semantic",
                        sensitivity="normal",
                        confidence=0.82,
                    ),
                    proposal_index=0,
                )

        memory_id = first.memory_id
        assert client.get("/api/v1/memory/search?q=calibration", headers=headers).json() == []
        detail = client.get(f"/api/v1/memory/{memory_id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["provenance"][0]["source_type"] == "agent"
        assert detail.json()["provenance"][0]["actor"] == "agent:research"

        approved = client.post(f"/api/v1/memory/{memory_id}/approve", headers=headers)
        assert approved.status_code == 200
        assert approved.json()["status"] == "active"
        assert len(client.get("/api/v1/memory/search?q=calibration", headers=headers).json()) == 1
    finally:
        cleanup()


def test_agent_proposal_batch_is_atomic_when_one_candidate_exceeds_grant(session_factory) -> None:
    import pytest

    from sparkle.memory.errors import MemoryForbidden
    from sparkle.memory.grants import AgentMemoryProposal, agent_memory_grants
    from sparkle.memory.models import MemoryProvenance

    client, headers = make_client(session_factory)
    try:
        create_profile_and_grant_memory(client, headers)
        grant = client.post(
            "/api/v1/memory/agent-grants",
            headers=headers,
            json={
                "agent_id": "research", "scope": "personal",
                "categories": ["semantic"], "max_sensitivity": "normal",
                "can_read": False, "can_propose": True,
            },
        )
        assert grant.status_code == 201
        with session_factory() as db:
            with pytest.raises(MemoryForbidden):
                agent_memory_grants.propose_many(
                    db,
                    agent_id="research",
                    task_id="task-proposal-atomic-001",
                    scope="personal",
                    proposals=[
                        AgentMemoryProposal(
                            content="Allowed semantic proposal.",
                            category="semantic",
                            sensitivity="normal",
                        ),
                        AgentMemoryProposal(
                            content="Disallowed identity proposal.",
                            category="identity",
                            sensitivity="normal",
                        ),
                    ],
                )
            assert db.query(MemoryProvenance).filter_by(
                source_ref="task-proposal-atomic-001"
            ).count() == 0
    finally:
        cleanup()
