import pytest
from pydantic import ValidationError

from researchlens_backend.core.config import Settings


def test_default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify settings defaults when environment variables are absent."""
    monkeypatch.delenv("RESEARCHLENS_ENVIRONMENT", raising=False)
    monkeypatch.delenv("RESEARCHLENS_SERVICE_NAME", raising=False)

    settings = Settings()

    assert settings.environment == "development"
    assert settings.service_name == "researchlens-backend"
    assert settings.openalex_timeout == 10.0


def test_environment_variable_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify settings are overridden by environment variables."""
    monkeypatch.setenv("RESEARCHLENS_ENVIRONMENT", "production")
    monkeypatch.setenv("RESEARCHLENS_SERVICE_NAME", "custom-service")

    settings = Settings()

    assert settings.environment == "production"
    assert settings.service_name == "custom-service"


def test_invalid_environment_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that an invalid environment value raises a ValidationError."""
    monkeypatch.setenv("RESEARCHLENS_ENVIRONMENT", "invalid_env")

    with pytest.raises(ValidationError):
        Settings()
