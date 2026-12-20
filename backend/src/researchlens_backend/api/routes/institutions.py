from typing import Annotated

from fastapi import APIRouter, Path, Query

from researchlens_backend.api.dependencies import (
    IngestionDep,
    InstitutionsDep,
    PublicationsDep,
    RunsDep,
)
from researchlens_backend.api.errors import (
    ERROR_RESPONSES,
    NOT_FOUND,
    SOURCE_ERRORS,
    not_found,
)
from researchlens_backend.api.schemas import (
    InstitutionDetail,
    InstitutionOverview,
    InstitutionSearch,
    Page,
)
from researchlens_backend.repositories import PublicationFilter

router = APIRouter(
    prefix="/institutions", tags=["institutions"], responses=ERROR_RESPONSES
)

InstitutionId = Annotated[
    str, Path(pattern=r"^I\d+$", max_length=30, examples=["I91712215"])
]


# Declared before "/{institution_id}" so "search" is not read as an ID.
@router.get("/search", responses=SOURCE_ERRORS)
def search_institutions(
    service: IngestionDep,
    q: Annotated[str, Query(min_length=2, max_length=200, description="Name")],
) -> InstitutionSearch:
    """Ask OpenAlex for institutions by name. Nothing is stored."""
    query = q.strip()
    return InstitutionSearch(query=query, items=service.search_institutions(query))


@router.get("")
def list_institutions(
    institutions: InstitutionsDep,
    publications: PublicationsDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[InstitutionOverview]:
    """Institutions that have been ingested, ordered by OpenAlex ID."""
    stored = institutions.list_institutions(limit=limit, offset=offset)
    items = tuple(
        InstitutionOverview.build(
            item,
            publications.count(
                PublicationFilter(institution_id=item.institution.openalex_id)
            ),
        )
        for item in stored
    )
    return Page(items=items, total=institutions.count(), limit=limit, offset=offset)


@router.get("/{institution_id}", responses=NOT_FOUND)
def get_institution(
    institution_id: InstitutionId,
    institutions: InstitutionsDep,
    publications: PublicationsDep,
    runs: RunsDep,
) -> InstitutionDetail:
    """One stored institution with its record count and latest ingestion run."""
    stored = institutions.get(institution_id)
    if stored is None:
        raise not_found("institution", institution_id)
    latest = runs.list_runs(institution_id=institution_id, limit=1)
    return InstitutionDetail(
        institution=stored.institution,
        created_at=stored.created_at,
        updated_at=stored.updated_at,
        work_records=publications.count(
            PublicationFilter(institution_id=institution_id)
        ),
        ingestion_runs=runs.count(institution_id=institution_id),
        latest_run=latest[0] if latest else None,
    )
