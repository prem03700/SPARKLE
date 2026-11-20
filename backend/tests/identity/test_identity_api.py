from __future__ import annotations

from collections.abc import Generator

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from sparkle.db.base import Base
from sparkle.db.session import get_db
from sparkle.identity import models as identity_models  # noqa: F401
from sparkle.main import app

ORIGIN = "http://127.0.0.1:5173"


def test_profile_preferences_and_consent_are_explicit_and_versioned() -> None:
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
    try:
        client = TestClient(app)
        token = client.get("/api/v1/session", headers={"Origin": ORIGIN}).json()[
            "access_token"
        ]
        headers = {"Origin": ORIGIN, "Authorization": f"Bearer {token}"}

        # No profile is silently created from environment or model inference.
        assert client.get("/api/v1/identity/profile", headers=headers).status_code == 404
        created = client.post(
            "/api/v1/identity/profile",
            headers=headers,
            json={"display_name": "Local User", "locale": "en", "timezone": "Asia/Kolkata"},
        )
        assert created.status_code == 201
        assert created.json()["version"] == 1
        assert created.json()["sensitivity"] == "personal"

        updated = client.patch(
            "/api/v1/identity/profile",
            headers=headers,
            json={"expected_version": 1, "preferred_name": "Prem"},
        )
        assert updated.status_code == 200 and updated.json()["version"] == 2
        stale = client.patch(
            "/api/v1/identity/profile",
            headers=headers,
            json={"expected_version": 1, "locale": "te"},
        )
        assert stale.status_code == 409

        unconfirmed = client.post(
            "/api/v1/identity/preferences",
            headers=headers,
            json={"key": "response.style", "value": "concise", "confirmed_by_user": False},
        )
        assert unconfirmed.status_code == 422
        preference = client.post(
            "/api/v1/identity/preferences",
            headers=headers,
            json={
                "key": "response.style",
                "value": "concise",
                "sensitivity": "personal",
                "confirmed_by_user": True,
            },
        )
        assert preference.status_code == 201
        assert preference.json()["source"] == "explicit_user"
        assert preference.json()["value"] == "concise"

        status_url = "/api/v1/identity/consents/status?purpose=local_model_processing&scope=ollama"
        assert client.get(status_url, headers=headers).json()["allowed"] is False
        granted = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "local_model_processing",
                "scope": "ollama",
                "decision": "granted",
                "confirmed_by_user": True,
            },
        )
        assert granted.status_code == 201
        assert client.get(status_url, headers=headers).json()["allowed"] is True
        revoked = client.post(
            "/api/v1/identity/consents",
            headers=headers,
            json={
                "purpose": "local_model_processing",
                "scope": "ollama",
                "decision": "revoked",
                "confirmed_by_user": True,
            },
        )
        assert revoked.status_code == 201
        assert client.get(status_url, headers=headers).json()["allowed"] is False

        deleted = client.delete("/api/v1/identity/preferences/response.style", headers=headers)
        assert deleted.status_code == 204
        assert client.get("/api/v1/identity/preferences", headers=headers).json() == []
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()
