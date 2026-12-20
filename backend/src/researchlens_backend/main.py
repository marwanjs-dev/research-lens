import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from pymongo.errors import PyMongoError

from researchlens_backend.api.dependencies import (
    get_database_dependency,
    get_mongo_client,
    get_openalex_http_client,
)
from researchlens_backend.api.errors import (
    SOURCE_ERRORS,
    ApiError,
    install_error_handlers,
)
from researchlens_backend.api.routes import (
    analytics,
    ingestions,
    institutions,
    publications,
)
from researchlens_backend.core.config import settings
from researchlens_backend.core.logging import configure_logging
from researchlens_backend.db.indexes import ensure_indexes
from researchlens_backend.db.mongodb import check_mongodb, create_client, get_database
from researchlens_backend.ingestions.exceptions import PaginationError
from researchlens_backend.ingestions.models import OpenAlexWorksPage
from researchlens_backend.ingestions.openalex import OpenAlexClient
from researchlens_backend.services.ingestion import describe

logger = logging.getLogger(__name__)

__all__ = [
    "app",
    "get_database_dependency",
    "get_mongo_client",
    "get_openalex_http_client",
    "settings",
]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Own the shared HTTP and MongoDB clients for the life of the process."""
    configure_logging()
    with (
        httpx.Client(
            base_url=settings.openalex_base_url,
            timeout=settings.openalex_timeout,
        ) as http_client,
        httpx.Client(
            base_url=settings.crossref_base_url,
            timeout=settings.crossref_timeout,
        ) as crossref_client,
        create_client(settings) as mongo_client,
    ):
        app.state.openalex_http_client = http_client
        app.state.crossref_http_client = crossref_client
        app.state.mongo_client = mongo_client
        try:
            ensure_indexes(get_database(mongo_client, settings))
        except PyMongoError as exc:
            # Start anyway: /ready reports the database as unavailable.
            logger.warning("mongodb_indexes_not_ensured error=%s", type(exc).__name__)
        yield
    app.state.mongo_client = None
    app.state.openalex_http_client = None
    app.state.crossref_http_client = None


app = FastAPI(
    title="ResearchLens API",
    version="1.0.0",
    summary="Institutional research intelligence and data verification.",
    description=(
        "Ingest an institution's works from OpenAlex, verify them against "
        "Crossref, and read the stored records, their evidence and analytics. "
        "There is no authentication: run it on a trusted network only. "
        'Every error has the form {"error": {"code", "message", "details"}}.'
    ),
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)
install_error_handlers(app)
app.include_router(institutions.router)
app.include_router(ingestions.router)
app.include_router(publications.router)
app.include_router(analytics.router)


@app.get("/health", response_model=dict[str, str], tags=["service"])
def get_health_status() -> dict[str, str]:
    """
    Get the health status of the application.

    Returns:
        dict: A dictionary containing the health status.
    """
    return {"status": "healthy", "service": settings.service_name}


@app.get("/ready", tags=["service"])
def get_readiness_status(request: Request, response: Response) -> dict[str, str]:
    """
    Get the readiness status of the application.

    Returns:
        dict: A dictionary containing the readiness status.
    """
    is_ready = check_mongodb(getattr(request.app.state, "mongo_client", None))

    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "not ready", "service": settings.service_name}

    return {"status": "ready", "service": settings.service_name}


def get_openalex_client(
    http_client: Annotated[httpx.Client, Depends(get_openalex_http_client)],
) -> OpenAlexClient:
    api_key = settings.openalex_api_key
    if api_key is None:
        raise ApiError(
            503, "source_not_configured", "No OpenAlex API key is configured."
        )
    return OpenAlexClient(client=http_client, api_key=api_key.get_secret_value())


@app.get(
    "/works",
    response_model=OpenAlexWorksPage,
    tags=["service"],
    responses=SOURCE_ERRORS,
)
def get_works(
    institution_id: Annotated[str, Query(min_length=1, max_length=100)],
    year: Annotated[int, Query(ge=1000, le=9999)],
    client: Annotated[OpenAlexClient, Depends(get_openalex_client)],
    per_page: Annotated[int, Query(ge=1, le=200)] = 10,
) -> OpenAlexWorksPage:
    """Pass one page of works through from OpenAlex, unverified and unstored.

    Kept for backward compatibility; the stored, verified records are under
    /publications.
    """
    try:
        return client.get_works(
            institution_id=institution_id,
            year=year,
            per_page=per_page,
        )
    except (httpx.HTTPError, ValidationError, PaginationError) as exc:
        raise ApiError(
            502, "source_unavailable", f"OpenAlex: {describe(exc)}"
        ) from None
