"""What handlers receive: shared connections, repositories and services.

Tests replace these through ``app.dependency_overrides``.
"""

from typing import Annotated

import httpx
from fastapi import Depends, Query, Request
from pymongo import MongoClient
from pymongo.database import Database

from researchlens_backend.api.errors import ServiceNotReadyError, invalid
from researchlens_backend.core.config import settings
from researchlens_backend.db.mongodb import Document, get_database
from researchlens_backend.reconciliation.models import Classification
from researchlens_backend.repositories import (
    IngestionRunRepository,
    InstitutionRepository,
    PublicationRepository,
)
from researchlens_backend.services.analytics import AnalyticsFilter, AnalyticsService
from researchlens_backend.services.ingestion import (
    IngestionService,
    build_ingestion_service,
)
from researchlens_backend.validation.identifiers import normalize_openalex_id


def _http_client(request: Request, attribute: str, name: str) -> httpx.Client:
    http_client = getattr(request.app.state, attribute, None)
    if not isinstance(http_client, httpx.Client):
        raise ServiceNotReadyError(f"{name} HTTP client is not available")
    return http_client


def get_openalex_http_client(request: Request) -> httpx.Client:
    return _http_client(request, "openalex_http_client", "OpenAlex")


def get_crossref_http_client(request: Request) -> httpx.Client:
    return _http_client(request, "crossref_http_client", "Crossref")


def get_mongo_client(request: Request) -> MongoClient[Document]:
    mongo_client = getattr(request.app.state, "mongo_client", None)
    if not isinstance(mongo_client, MongoClient):
        raise ServiceNotReadyError("MongoDB client is not available")
    return mongo_client


def get_database_dependency(
    mongo_client: Annotated[MongoClient[Document], Depends(get_mongo_client)],
) -> Database[Document]:
    """The application database; repositories are built on top of this."""
    return get_database(mongo_client, settings)


DatabaseDep = Annotated[Database[Document], Depends(get_database_dependency)]


def get_institutions(database: DatabaseDep) -> InstitutionRepository:
    return InstitutionRepository(database)


def get_publications(database: DatabaseDep) -> PublicationRepository:
    return PublicationRepository(database)


def get_runs(database: DatabaseDep) -> IngestionRunRepository:
    return IngestionRunRepository(database)


def get_analytics(database: DatabaseDep) -> AnalyticsService:
    return AnalyticsService(database)


def get_ingestion_service(
    openalex_http: Annotated[httpx.Client, Depends(get_openalex_http_client)],
    crossref_http: Annotated[httpx.Client, Depends(get_crossref_http_client)],
    database: DatabaseDep,
) -> IngestionService:
    return build_ingestion_service(
        settings,
        openalex_http=openalex_http,
        crossref_http=crossref_http,
        database=database,
    )


InstitutionsDep = Annotated[InstitutionRepository, Depends(get_institutions)]
PublicationsDep = Annotated[PublicationRepository, Depends(get_publications)]
RunsDep = Annotated[IngestionRunRepository, Depends(get_runs)]
AnalyticsDep = Annotated[AnalyticsService, Depends(get_analytics)]
IngestionDep = Annotated[IngestionService, Depends(get_ingestion_service)]

# --- shared query parameters ----------------------------------------------------


def institution_id_query(
    institution_id: Annotated[
        str | None,
        Query(description="OpenAlex institution ID, e.g. I91712215", max_length=100),
    ] = None,
) -> str | None:
    """Accepts ``I91712215`` or the OpenAlex URL; returns the short form."""
    if institution_id is None:
        return None
    normalized = normalize_openalex_id(institution_id, "I")
    if normalized is None:
        raise invalid(
            "not an OpenAlex institution ID such as I91712215",
            "query.institution_id",
        )
    return normalized


InstitutionIdQuery = Annotated[str | None, Depends(institution_id_query)]


class Period:
    """``year`` (one year) or ``from_year``/``to_year`` (a range), validated."""

    def __init__(
        self,
        year: Annotated[
            int | None, Query(ge=1000, le=9999, description="One publication year")
        ] = None,
        from_year: Annotated[
            int | None, Query(ge=1000, le=9999, description="First publication year")
        ] = None,
        to_year: Annotated[
            int | None, Query(ge=1000, le=9999, description="Last publication year")
        ] = None,
    ) -> None:
        if year is not None and (from_year is not None or to_year is not None):
            raise invalid("use either year or from_year/to_year", "query.year")
        if from_year is not None and to_year is not None and to_year < from_year:
            raise invalid("to_year must not be before from_year", "query.to_year")
        self.from_year = year if year is not None else from_year
        self.to_year = year if year is not None else to_year


def analytics_filter(
    institution_id: InstitutionIdQuery,
    period: Annotated[Period, Depends()],
    status: Annotated[
        Classification | None, Query(description="Reconciliation status")
    ] = None,
    exclude_identity_conflicts: Annotated[
        bool, Query(description="Leave out records flagged with an identity conflict")
    ] = False,
) -> AnalyticsFilter:
    return AnalyticsFilter(
        institution_id=institution_id,
        from_year=period.from_year,
        to_year=period.to_year,
        status=status,
        exclude_identity_conflicts=exclude_identity_conflicts,
    )


AnalyticsFilterDep = Annotated[AnalyticsFilter, Depends(analytics_filter)]
