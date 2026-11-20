from __future__ import annotations

from fastapi.testclient import TestClient

from sparkle.main import app


def test_browser_session_is_only_issued_to_configured_origin() -> None:
    client = TestClient(app)
    denied = client.get("/api/v1/session")
    assert denied.status_code == 403

    response = client.get(
        "/api/v1/session", headers={"Origin": "http://127.0.0.1:5173"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "Bearer"
    assert len(body["access_token"]) >= 40


def test_private_reads_and_mutations_require_ephemeral_bearer() -> None:
    client = TestClient(app)
    path = "/api/v1/workflows"
    payload = {"goal": "test", "idempotency_key": "test-00000001"}

    private_read = client.get("/api/v1/intelligence/models")
    assert private_read.status_code == 401

    hostile = client.post(path, json=payload, headers={"Origin": "https://evil.example"})
    assert hostile.status_code == 403

    no_token = client.post(
        path, json=payload, headers={"Origin": "http://127.0.0.1:5173"}
    )
    assert no_token.status_code == 401

    token = client.get(
        "/api/v1/session", headers={"Origin": "http://127.0.0.1:5173"}
    ).json()["access_token"]
    private_read_ok = client.get("/api/v1/intelligence/models", headers={"Authorization": f"Bearer {token}"})
    assert private_read_ok.status_code == 200

    accepted = client.post(
        "/api/v1/intelligence/infer",
        json={},
        headers={
            "Origin": "http://127.0.0.1:5173",
            "Authorization": f"Bearer {token}",
        },
    )
    assert accepted.status_code == 404  # auth passed; inference HTTP surface remains absent


def test_workflow_history_endpoint_requires_session_and_returns_page() -> None:
    with TestClient(app) as client:
        token_response = client.get(
            "/api/v1/session", headers={"Origin": "http://127.0.0.1:5173"}
        )
        assert token_response.status_code == 200
        token = token_response.json()["access_token"]

        denied = client.get("/api/v1/workflows")
        assert denied.status_code == 401

        response = client.get(
            "/api/v1/workflows?limit=5&offset=0",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["limit"] == 5
        assert body["offset"] == 0
        assert isinstance(body["items"], list)


def test_invalid_host_is_rejected() -> None:
    client = TestClient(app)
    response = client.get("/api/v1/health", headers={"Host": "attacker.example"})
    assert response.status_code == 400


def test_non_loopback_client_is_rejected_even_with_local_host_header() -> None:
    client = TestClient(app, client=("192.0.2.10", 12345))
    response = client.get("/api/v1/health", headers={"Host": "127.0.0.1"})
    assert response.status_code == 403
    assert response.json()["error"] == "loopback_client_required"


def test_session_bootstrap_accepts_same_origin_referer_and_cors_preflight() -> None:
    client = TestClient(app)
    boot = client.get(
        "/api/v1/session", headers={"Referer": "http://127.0.0.1:5173/"}
    )
    assert boot.status_code == 200

    preflight = client.options(
        "/api/v1/identity/profile",
        headers={
            "Origin": "http://127.0.0.1:5173",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "authorization,content-type,idempotency-key",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert "idempotency-key" in preflight.headers["access-control-allow-headers"].lower()
