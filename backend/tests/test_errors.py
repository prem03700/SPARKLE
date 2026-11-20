from fastapi.testclient import TestClient

from sparkle.core.errors import SparkleError
from sparkle.main import app


@app.get("/api/v1/test-error", include_in_schema=False)
def _error_route():
    raise SparkleError("TEST_REJECTED", "Test rejection", 409)


client = TestClient(app)


def test_error_envelope_contains_request_id() -> None:
    origin = "http://127.0.0.1:5173"
    token = client.get("/api/v1/session", headers={"Origin": origin}).json()["access_token"]
    response = client.get(
        "/api/v1/test-error",
        headers={
            "X-Request-ID": "error-test-001",
            "Origin": origin,
            "Authorization": f"Bearer {token}",
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "TEST_REJECTED"
    assert response.json()["error"]["request_id"] == "error-test-001"
