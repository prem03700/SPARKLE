from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from sparkle.api.v1.intelligence import get_gateway
from sparkle.db.base import Base
from sparkle.db.session import get_db
from sparkle.identity import models as identity_models  # noqa: F401
from sparkle.conversations import models as conversation_models  # noqa: F401
from sparkle.conversations.models import ConversationTurnRecord
from sparkle.intelligence.contracts import ErrorCode, ErrorInfo, InferenceResult, ResultStatus
from sparkle.main import app

ORIGIN = "http://127.0.0.1:5173"


class FakeGateway:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.last_request = None
        self.call_count = 0

    async def infer(self, request):
        self.last_request = request
        self.call_count += 1
        if self.fail:
            return InferenceResult(
                request_id=request.request_id,
                status=ResultStatus.RETRYABLE_FAILURE,
                error=ErrorInfo(
                    code=ErrorCode.PROVIDER_UNAVAILABLE,
                    message="local provider unavailable",
                    retryable=True,
                ),
            )
        return InferenceResult(
            request_id=request.request_id,
            status=ResultStatus.SUCCESS,
            model_id="test-local-model",
            provider="ollama",
            text="A test response. I did not execute any actions.",
        )


def make_client(gateway: FakeGateway):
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
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_db() -> Generator[Session, None, None]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_gateway] = lambda: gateway
    client = TestClient(app)
    token = client.get("/api/v1/session", headers={"Origin": ORIGIN}).json()["access_token"]
    headers = {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}
    return client, headers, engine


def cleanup(engine) -> None:
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_gateway, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_conversation_requires_explicit_local_model_consent_and_marks_output_untrusted() -> None:
    gateway = FakeGateway()
    client, headers, engine = make_client(gateway)
    try:
        no_profile = client.post("/api/v1/conversations", headers=headers, json={})
        assert no_profile.status_code == 403

        profile = client.post(
            "/api/v1/identity/profile", headers=headers, json={"display_name": "Local User"}
        )
        assert profile.status_code == 201
        created = client.post("/api/v1/conversations", headers=headers, json={})
        assert created.status_code == 201
        conversation_id = created.json()["conversation_id"]

        blocked = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers={**headers, "Idempotency-Key": "turn-consent-0001"},
            json={"content": "Do a research task."},
        )
        assert blocked.status_code == 403
        assert "consent" in blocked.json()["detail"]
        assert client.get(f"/api/v1/conversations/{conversation_id}", headers=headers).json()["messages"] == []

        grant = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "local_model_processing",
                "scope": "ollama",
                "decision": "granted",
                "confirmed_by_user": True,
            },
        )
        assert grant.status_code == 201
        turn_headers = {**headers, "Idempotency-Key": "turn-local-0001"}
        sent = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=turn_headers,
            json={"content": "Explain local-first architecture."},
        )
        assert sent.status_code == 200
        body = sent.json()
        assert body["assistant_message"]["output_trust"] == "untrusted"
        assert body["assistant_message"]["content"].startswith("A test response")
        assert body["replayed"] is False
        replay = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=turn_headers,
            json={"content": "Explain local-first architecture."},
        )
        assert replay.status_code == 200
        assert replay.json()["replayed"] is True
        assert replay.json()["assistant_message"]["message_id"] == body["assistant_message"]["message_id"]
        assert gateway.call_count == 1
        conflict = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=turn_headers,
            json={"content": "Different content"},
        )
        assert conflict.status_code == 409
        assert gateway.call_count == 1
        assert gateway.last_request.allow_remote is False
        assert gateway.last_request.messages[0].role.value == "system"
        assert all(not hasattr(gateway.last_request, "tools") for _ in [0])

        detail = client.get(f"/api/v1/conversations/{conversation_id}", headers=headers)
        assert [message["role"] for message in detail.json()["messages"]] == ["user", "assistant"]
        deleted = client.delete(f"/api/v1/conversations/{conversation_id}", headers=headers)
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/conversations/{conversation_id}", headers=headers).status_code == 404
    finally:
        cleanup(engine)


def test_provider_failure_is_not_fabricated_and_user_message_remains_persisted() -> None:
    gateway = FakeGateway(fail=True)
    client, headers, engine = make_client(gateway)
    try:
        client.post("/api/v1/identity/profile", headers=headers, json={"display_name": "Local User"})
        client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "local_model_processing",
                "scope": "ollama",
                "decision": "granted",
                "confirmed_by_user": True,
            },
        )
        conversation_id = client.post("/api/v1/conversations", headers=headers, json={}).json()[
            "conversation_id"
        ]
        turn_headers = {**headers, "Idempotency-Key": "turn-retry-0001"}
        response = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=turn_headers,
            json={"content": "Try a local inference."},
        )
        assert response.status_code == 502
        assert response.json()["detail"]["retryable"] is True
        detail = client.get(f"/api/v1/conversations/{conversation_id}", headers=headers).json()
        assert [message["role"] for message in detail["messages"]] == ["user"]
        gateway.fail = False
        retry = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=turn_headers,
            json={"content": "Try a local inference."},
        )
        assert retry.status_code == 200
        assert retry.json()["replayed"] is False
        assert gateway.call_count == 2
        detail = client.get(f"/api/v1/conversations/{conversation_id}", headers=headers).json()
        assert [message["role"] for message in detail["messages"]] == ["user", "assistant"]
        assert detail["messages"][0]["message_id"] == retry.json()["user_message"]["message_id"]
    finally:
        cleanup(engine)


def test_active_turn_lease_blocks_duplicate_and_idempotency_header_is_required() -> None:
    gateway = FakeGateway()
    client, headers, engine = make_client(gateway)
    try:
        client.post("/api/v1/identity/profile", headers=headers, json={"display_name": "Local User"})
        client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "local_model_processing",
                "scope": "ollama",
                "decision": "granted",
                "confirmed_by_user": True,
            },
        )
        conversation_id = client.post("/api/v1/conversations", headers=headers, json={}).json()[
            "conversation_id"
        ]
        missing_key = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=headers,
            json={"content": "A turn without an idempotency key."},
        )
        assert missing_key.status_code == 422

        content = "A request that is already running."
        now = datetime.now(UTC)
        from sqlalchemy.orm import Session

        with Session(engine) as db:
            db.add(
                ConversationTurnRecord(
                    turn_id="lease-test-turn",
                    conversation_id=conversation_id,
                    idempotency_key="lease-test-0001",
                    request_hash=sha256(content.encode()).hexdigest(),
                    status="pending",
                    lease_expires_at=(now + timedelta(seconds=120)).isoformat(),
                    created_at=now.isoformat(),
                    updated_at=now.isoformat(),
                )
            )
            db.commit()

        active = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers={**headers, "Idempotency-Key": "lease-test-0001"},
            json={"content": content},
        )
        assert active.status_code == 409
        assert active.headers["retry-after"] == "2"
        assert gateway.last_request is None
    finally:
        cleanup(engine)
