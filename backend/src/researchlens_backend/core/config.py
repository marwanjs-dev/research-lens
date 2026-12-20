from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration for the ResearchLens backend."""

    model_config = SettingsConfigDict(
        env_prefix="RESEARCHLENS_",
    )

    service_name: str = "researchlens-backend"
    environment: Literal["development", "production", "testing"] = "development"

    mongodb_host: str = "localhost"
    mongodb_port: int = 27017
    mongodb_database: str = "researchlens"
    mongodb_username: str | None = None
    mongodb_password: SecretStr | None = None
    # Budget of the readiness ping, i.e. how quickly an unreachable database
    # is reported as "not ready" (milliseconds).
    mongodb_server_selection_timeout_ms: int = Field(default=3000, gt=0)
    mongodb_connect_timeout_ms: int = Field(default=3000, gt=0)
    # Upper bound for one complete database operation, including the time
    # spent finding a server and waiting for a pooled connection (milliseconds).
    mongodb_operation_timeout_ms: int = Field(default=10000, gt=0)
    mongodb_max_pool_size: int = Field(default=20, gt=0)

    openalex_api_key: SecretStr | None = None
    openalex_base_url: str = "https://api.openalex.org"
    openalex_timeout: float = 10.0

    crossref_base_url: str = "https://api.crossref.org"
    crossref_email: str | None = None
    crossref_timeout: float = 15.0

    # Attempts per external HTTP request, including the first one.
    http_max_attempts: int = Field(default=3, ge=1, le=10)
    # Pause between Crossref lookups during ingestion (seconds).
    crossref_request_delay: float = Field(default=0.1, ge=0)
    # A run without recorded progress for this long is considered interrupted.
    ingestion_stale_after_minutes: int = Field(default=15, gt=0)

    # Browser origins allowed to call the API (JSON list in the environment).
    cors_allowed_origins: list[str] = [
        "http://localhost:5173",
        "http://localhost:3000",
    ]
    # Largest ingestion one API request may start; it runs synchronously.
    api_max_ingestion_records: int = Field(default=200, ge=1, le=500)

    pubmed_base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    pubmed_timeout: float = 15.0


settings = Settings()
