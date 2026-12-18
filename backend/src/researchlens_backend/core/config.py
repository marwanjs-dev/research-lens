from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration for the ResearchLens backend."""

    model_config = SettingsConfigDict(
        env_prefix="RESEARCHLENS_",
    )

    service_name: str = "researchlens-backend"
    environment: Literal[
        "development", "production", "testing"
    ] = "development"


settings = Settings()