from typing import Any, cast

from fastapi import FastAPI, Response, status

from researchlens_backend.core.config import settings
from researchlens_backend.db.mongodb import check_mongodb

import httpx
from researchlens_backend.ingestions.openalex import OpenAlexClient


# Create a FastAPI application instance
app = FastAPI(title="ResearchLens API", version="1.0.0")


@app.get("/health", response_model=dict[str, str])
def get_health_status() -> dict[str, str]:
    """
    Get the health status of the application.

    Returns:
        dict: A dictionary containing the health status.
    """
    return {"status": "healthy", "service": settings.service_name}


@app.get("/ready")
def get_readiness_status(response: Response) -> dict[str, str]:
    """
    Get the readiness status of the application.

    Returns:
        dict: A dictionary containing the readiness status.
    """
    is_ready = check_mongodb()

    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "not ready", "service": settings.service_name}

    return {"status": "ready", "service": settings.service_name}

@app.get("/works", response_model=dict[str, Any])



@app.get("/works", response_model=dict[str, Any])
def get_works(
    institution_id: str,
    year: int,
    per_page: int = 10,
) -> dict[str, Any]:
    """Retrieve publications from OpenAlex."""

    client = OpenAlexClient(
        base_url=str(settings.openalex_base_url),
        api_key=settings.openalex_api_key.get_secret_value(),
    )

    return client.get_works(
        institution_id=institution_id,
        year=year,
        per_page=per_page,
    )