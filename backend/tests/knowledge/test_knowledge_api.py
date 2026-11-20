from __future__ import annotations
from collections.abc import Generator
from sqlalchemy import text
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient
from sparkle.db.session import get_db
from sparkle.main import app
from sparkle.knowledge.models import (
    KnowledgeClaimRow,
    KnowledgeChunkRow,
    KnowledgeDocumentRow,
    KnowledgeEvidenceRow,
    KnowledgeSourceRow,
)

ORIGIN = "http://127.0.0.1:5173"


def make_client(session_factory):
    def override_db() -> Generator[Session, None, None]:
        with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    client = TestClient(app)
    token = client.get("/api/v1/session", headers={"Origin": ORIGIN}).json()["access_token"]
    return client, {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}


def cleanup():
    app.dependency_overrides.pop(get_db, None)


def setup_identity(client, headers, *, grant=True):
    profile = client.post(
        "/api/v1/identity/profile", headers=headers, json={"display_name": "Knowledge Test"}
    )
    assert profile.status_code == 201
    if grant:
        consent = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "knowledge_persistence",
                "scope": "local",
                "decision": "granted",
                "confirmed_by_user": True,
            },
        )
        assert consent.status_code == 201


def make_source(client, headers, title="Research notes"):
    response = client.post(
        "/api/v1/knowledge/sources",
        headers=headers,
        json={
            "source_type": "user_note",
            "title": title,
            "sensitivity": "personal",
            "confirmed_by_user": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def ingest(client, headers, source_id, title, content):
    response = client.post(
        f"/api/v1/knowledge/sources/{source_id}/documents",
        headers=headers,
        json={
            "title": title,
            "content": content,
            "confirmed_by_user": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_knowledge_writes_require_profile_and_dedicated_consent(session_factory):
    client, headers = make_client(session_factory)
    try:
        no_profile = client.post(
            "/api/v1/knowledge/sources",
            headers=headers,
            json={
                "source_type": "user_note",
                "title": "No profile",
                "confirmed_by_user": True,
            },
        )
        assert no_profile.status_code == 403
        setup_identity(client, headers, grant=False)
        no_consent = client.post(
            "/api/v1/knowledge/sources",
            headers=headers,
            json={
                "source_type": "user_note",
                "title": "No consent",
                "confirmed_by_user": True,
            },
        )
        assert no_consent.status_code == 403
        consent = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "knowledge_persistence",
                "scope": "local",
                "decision": "granted",
                "confirmed_by_user": True,
            },
        )
        assert consent.status_code == 201
        assert make_source(client, headers)["access_policy"] == "local_private"
    finally:
        cleanup()


def test_ingestion_is_content_hashed_chunked_and_searchable(session_factory):
    client, headers = make_client(session_factory)
    try:
        setup_identity(client, headers)
        source = make_source(client, headers)
        content = ("A baseline paragraph about robot calibration.\n" * 40) + (
            "Quantum sensor drift requires temperature compensation.\n" * 40
        )
        doc = ingest(client, headers, source["source_id"], "Calibration study", content)
        assert doc["chunk_count"] >= 2
        assert doc["byte_size"] == len(content.encode("utf-8"))
        duplicate = ingest(client, headers, source["source_id"], "Duplicate title", content)
        assert duplicate["document_id"] == doc["document_id"]
        assert duplicate["replayed"] is True
        results = client.get(
            "/api/v1/knowledge/search?q=quantum+sensor+compensation", headers=headers
        )
        assert results.status_code == 200
        assert results.json()
        assert results.json()[0]["source_id"] == source["source_id"]
        assert (
            client.get(f"/api/v1/knowledge/documents/{doc['document_id']}", headers=headers).json()[
                "chunk_count"
            ]
            == doc["chunk_count"]
        )
    finally:
        cleanup()


def test_claims_require_evidence_and_user_verification(session_factory):
    client, headers = make_client(session_factory)
    try:
        setup_identity(client, headers)
        source = make_source(client, headers)
        doc = ingest(
            client,
            headers,
            source["source_id"],
            "Evidence",
            "The prototype achieved 92 percent classification accuracy in the test set.",
        )
        with session_factory() as db:
            chunk = db.query(KnowledgeChunkRow).filter_by(document_id=doc["document_id"]).one()
        no_evidence = client.post(
            "/api/v1/knowledge/claims",
            headers=headers,
            json={
                "statement": "The prototype achieved 92 percent accuracy.",
                "claim_type": "fact",
                "evidence": [],
                "confirmed_by_user": True,
            },
        )
        assert no_evidence.status_code == 422
        claim = client.post(
            "/api/v1/knowledge/claims",
            headers=headers,
            json={
                "statement": "The prototype achieved 92 percent accuracy.",
                "claim_type": "fact",
                "evidence": [{"chunk_id": chunk.chunk_id, "relation": "supports"}],
                "confirmed_by_user": True,
            },
        )
        assert claim.status_code == 201, claim.text
        assert claim.json()["status"] == "unverified"
        assert claim.json()["evidence"][0]["excerpt"].startswith("The prototype achieved")
        verified = client.post(
            f"/api/v1/knowledge/claims/{claim.json()['claim_id']}/verify",
            headers=headers,
            json={"confirmed_by_user": True},
        )
        assert verified.status_code == 200
        assert verified.json()["status"] == "verified"
        assert verified.json()["verified_by"] == "user:local"
    finally:
        cleanup()


def test_claim_without_supporting_evidence_cannot_be_verified(session_factory):
    client, headers = make_client(session_factory)
    try:
        setup_identity(client, headers)
        source = make_source(client, headers)
        doc = ingest(
            client,
            headers,
            source["source_id"],
            "Counter evidence",
            "The test did not measure the claimed performance.",
        )
        with session_factory() as db:
            chunk = db.query(KnowledgeChunkRow).filter_by(document_id=doc["document_id"]).one()
        claim = client.post(
            "/api/v1/knowledge/claims",
            headers=headers,
            json={
                "statement": "The prototype achieved 99 percent accuracy.",
                "claim_type": "hypothesis",
                "evidence": [{"chunk_id": chunk.chunk_id, "relation": "contradicts"}],
                "confirmed_by_user": True,
            },
        )
        assert claim.status_code == 201
        verify = client.post(
            f"/api/v1/knowledge/claims/{claim.json()['claim_id']}/verify",
            headers=headers,
            json={"confirmed_by_user": True},
        )
        assert verify.status_code == 409
        assert verify.json()["detail"] == "supporting_evidence_required"
    finally:
        cleanup()


def test_source_deletion_purges_document_chunks_fts_and_orphan_claims_even_after_consent_revoked(
    session_factory,
):
    client, headers = make_client(session_factory)
    try:
        setup_identity(client, headers)
        source = make_source(client, headers)
        doc = ingest(
            client,
            headers,
            source["source_id"],
            "Private note",
            "Unreleased prototype uses a cobalt calibration process.",
        )
        with session_factory() as db:
            chunk = db.query(KnowledgeChunkRow).filter_by(document_id=doc["document_id"]).one()
        claim = client.post(
            "/api/v1/knowledge/claims",
            headers=headers,
            json={
                "statement": "The prototype uses cobalt calibration.",
                "claim_type": "fact",
                "evidence": [{"chunk_id": chunk.chunk_id, "relation": "supports"}],
                "confirmed_by_user": True,
            },
        ).json()
        revoke = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "knowledge_persistence",
                "scope": "local",
                "decision": "revoked",
                "confirmed_by_user": True,
            },
        )
        assert revoke.status_code == 201
        deleted = client.request(
            "DELETE",
            f"/api/v1/knowledge/sources/{source['source_id']}",
            headers=headers,
            json={"confirmed_by_user": True},
        )
        assert deleted.status_code == 204
        assert client.get("/api/v1/knowledge/search?q=cobalt", headers=headers).json() == []
        assert (
            client.get(f"/api/v1/knowledge/claims/{claim['claim_id']}", headers=headers).status_code
            == 404
        )
        with session_factory() as db:
            assert (
                db.query(KnowledgeDocumentRow).filter_by(document_id=doc["document_id"]).count()
                == 0
            )
            assert db.query(KnowledgeChunkRow).filter_by(chunk_id=chunk.chunk_id).count() == 0
            assert db.query(KnowledgeClaimRow).filter_by(claim_id=claim["claim_id"]).count() == 0
            assert db.query(KnowledgeEvidenceRow).count() == 0
            assert db.execute(text("SELECT count(*) FROM know_fts")).scalar_one() == 0
            tombstone = db.get(KnowledgeSourceRow, source["source_id"])
            assert (
                tombstone.status == "deleted"
                and tombstone.title == "[deleted]"
                and tombstone.locator is None
            )
    finally:
        cleanup()


def test_invalid_evidence_offsets_are_rejected_without_persisting_claim(session_factory):
    client, headers = make_client(session_factory)
    try:
        setup_identity(client, headers)
        source = make_source(client, headers)
        doc = ingest(
            client,
            headers,
            source["source_id"],
            "Offsets",
            "Evidence is bounded to the stored chunk text.",
        )
        with session_factory() as db:
            chunk = db.query(KnowledgeChunkRow).filter_by(document_id=doc["document_id"]).one()
        response = client.post(
            "/api/v1/knowledge/claims",
            headers=headers,
            json={
                "statement": "The source contains a bounded evidence range.",
                "claim_type": "fact",
                "evidence": [
                    {
                        "chunk_id": chunk.chunk_id,
                        "relation": "supports",
                        "start_offset": 0,
                        "end_offset": 9999,
                    }
                ],
                "confirmed_by_user": True,
            },
        )
        assert response.status_code == 422
        with session_factory() as db:
            assert db.query(KnowledgeClaimRow).count() == 0
    finally:
        cleanup()


def test_verified_claim_survives_deletion_of_one_of_two_supporting_sources(session_factory):
    client, headers = make_client(session_factory)
    try:
        setup_identity(client, headers)
        source_a = make_source(client, headers, "Paper A")
        source_b = make_source(client, headers, "Paper B")
        doc_a = ingest(client, headers, source_a["source_id"], "Evidence A", "Independent test A supports the same claim.")
        doc_b = ingest(client, headers, source_b["source_id"], "Evidence B", "Independent test B also supports the same claim.")
        with session_factory() as db:
            chunk_a = db.query(KnowledgeChunkRow).filter_by(document_id=doc_a["document_id"]).one()
            chunk_b = db.query(KnowledgeChunkRow).filter_by(document_id=doc_b["document_id"]).one()
        claim = client.post("/api/v1/knowledge/claims", headers=headers, json={
            "statement": "Two independent tests support the claim.", "claim_type": "fact",
            "evidence": [
                {"chunk_id": chunk_a.chunk_id, "relation": "supports"},
                {"chunk_id": chunk_b.chunk_id, "relation": "supports"},
            ], "confirmed_by_user": True,
        }).json()
        verified = client.post(f"/api/v1/knowledge/claims/{claim['claim_id']}/verify", headers=headers, json={"confirmed_by_user": True})
        assert verified.status_code == 200
        assert len(verified.json()["evidence"]) == 2
        deleted = client.request("DELETE", f"/api/v1/knowledge/sources/{source_a['source_id']}", headers=headers, json={"confirmed_by_user": True})
        assert deleted.status_code == 204
        still_verified = client.get(f"/api/v1/knowledge/claims/{claim['claim_id']}", headers=headers)
        assert still_verified.status_code == 200
        assert still_verified.json()["status"] == "verified"
        assert len(still_verified.json()["evidence"]) == 1
        deleted_b = client.request("DELETE", f"/api/v1/knowledge/sources/{source_b['source_id']}", headers=headers, json={"confirmed_by_user": True})
        assert deleted_b.status_code == 204
        assert client.get(f"/api/v1/knowledge/claims/{claim['claim_id']}", headers=headers).status_code == 404
    finally:
        cleanup()


def test_search_filters_by_source_sensitivity_and_sanitizes_fts_syntax(session_factory):
    client, headers = make_client(session_factory)
    try:
        setup_identity(client, headers)
        normal = client.post("/api/v1/knowledge/sources", headers=headers, json={
            "source_type": "user_note", "title": "Public research", "sensitivity": "normal", "confirmed_by_user": True,
        }).json()
        restricted = client.post("/api/v1/knowledge/sources", headers=headers, json={
            "source_type": "user_note", "title": "Restricted research", "sensitivity": "restricted", "confirmed_by_user": True,
        }).json()
        ingest(client, headers, normal["source_id"], "Normal doc", "The cobalt sensor calibration procedure is documented.")
        ingest(client, headers, restricted["source_id"], "Restricted doc", "The cobalt sensor calibration procedure is restricted.")
        limited = client.get("/api/v1/knowledge/search?q=cobalt+calibration&max_sensitivity=personal", headers=headers)
        assert limited.status_code == 200
        assert all(item["sensitivity"] == "normal" for item in limited.json())
        adversarial = client.get("/api/v1/knowledge/search?q=cobalt+OR+%2A+%22+NEAR", headers=headers)
        assert adversarial.status_code == 200
    finally:
        cleanup()
