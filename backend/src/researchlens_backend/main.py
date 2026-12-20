from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, Request, Response, status

from researchlens_backend.core.config import settings
from researchlens_backend.db.mongodb import check_mongodb
from researchlens_backend.ingestions.models import OpenAlexWorksPage
from researchlens_backend.ingestions.openalex import OpenAlexClient


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    with httpx.Client(
        base_url=settings.openalex_base_url,
        timeout=settings.openalex_timeout,
    ) as http_client:
        app.state.openalex_http_client = http_client
        yield


app = FastAPI(
    title="ResearchLens API",
    version="1.0.0",
    lifespan=lifespan,
)


def get_openalex_http_client(request: Request) -> httpx.Client:
    http_client = getattr(request.app.state, "openalex_http_client", None)
    if not isinstance(http_client, httpx.Client):
        raise RuntimeError("OpenAlex HTTP client is not available")
    return http_client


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


@app.get("/works", response_model=OpenAlexWorksPage)
def get_works(
    institution_id: str,
    year: int,
    http_client: Annotated[httpx.Client, Depends(get_openalex_http_client)],
    per_page: int = 10,
) -> OpenAlexWorksPage:
    """Retrieve publications from OpenAlex."""

    api_key = settings.openalex_api_key
    if api_key is None:
        raise RuntimeError("OpenAlex API key is missing")

    client = OpenAlexClient(
        client=http_client,
        api_key=api_key.get_secret_value(),
    )

    return client.get_works(
        institution_id=institution_id,
        year=year,
        per_page=per_page,
    )
