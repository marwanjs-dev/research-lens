from typing import Literal

from pydantic import SecretStr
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

    openalex_api_key: SecretStr | None = None
    openalex_base_url: str = "https://api.openalex.org"
    openalex_timeout: float = 10.0

    crossref_base_url: str = "https://api.crossref.org"
    crossref_email: str | None = None
    crossref_timeout: float = 15.0

    pubmed_base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    pubmed_timeout: float = 15.0


settings = Settings()
