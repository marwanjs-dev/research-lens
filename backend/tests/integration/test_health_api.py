from fastapi.testclient import TestClient

from researchlens_backend.main import app

client = TestClient(app)


def test_health_endpoint() -> None:
    """Test that the health endpoint returns HTTP 200 and the expected response."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "service": "researchlens-backend",
    }


def test_unknown_endpoint() -> None:
    """Test that an unknown endpoint returns HTTP 404."""
    response = client.get("/unknown")

    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "not_found", "message": "Not Found", "details": []}
    }
