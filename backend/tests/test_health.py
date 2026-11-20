from fastapi.testclient import TestClient

from sparkle.main import app

client = TestClient(app)


def test_health_returns_service_status_and_request_id() -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": "test-request-001"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["version"] == app.version
    assert response.json()["request_id"] == "test-request-001"
    assert response.headers["X-Request-ID"] == "test-request-001"


def test_openapi_is_available() -> None:
    response = client.get("/api/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health" in response.json()["paths"]


def test_readiness_checks_primary_database() -> None:
    response = client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok"}
