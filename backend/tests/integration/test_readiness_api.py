import pytest
from fastapi.testclient import TestClient

from researchlens_backend import main

client = TestClient(main.app)


def test_readiness_when_database_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    GIVEN a Flask application configured for testing
    WHEN the '/readiness' endpoint is requested (GET)
    THEN check that the response is valid and the database is available
    """
    # Arrange
    monkeypatch.setattr(
        main,
        "check_mongodb",
        lambda client: True,
    )

    # Act
    response = client.get("/ready")

    # Assert
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_readiness_when_database_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    GIVEN a Flask application configured for testing
    WHEN the '/readiness' endpoint is requested (GET)
    THEN check that the response is valid and the database is available
    """
    # Arrange
    monkeypatch.setattr(
        main,
        "check_mongodb",
        lambda client: False,
    )

    # Act
    response = client.get("/ready")

    # Assert
    assert response.status_code == 503
    assert response.json()["status"] == "not ready"
