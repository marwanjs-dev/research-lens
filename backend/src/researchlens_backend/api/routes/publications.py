from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from researchlens_backend.api.dependencies import (
    InstitutionIdQuery,
    Period,
    PublicationsDep,
)
from researchlens_backend.api.errors import ERROR_RESPONSES, NOT_FOUND, not_found
from researchlens_backend.api.schemas import (
    Page,
    PublicationDetail,
    PublicationSummary,
)
from researchlens_backend.reconciliation.models import Classification
from researchlens_backend.repositories import PublicationEvidence, PublicationFilter
from researchlens_backend.repositories.publications import MAX_PAGE_SIZE

router = APIRouter(
    prefix="/publications", tags=["publications"], responses=ERROR_RESPONSES
)

WorkId = Annotated[str, Path(pattern=r"^W\d+$", max_length=30, examples=["W123"])]


@router.get("")
def list_publications(
    publications: PublicationsDep,
    institution_id: InstitutionIdQuery,
    period: Annotated[Period, Depends()],
    status: Annotated[
        Classification | None, Query(description="Reconciliation status")
    ] = None,
    needs_review: Annotated[bool | None, Query()] = None,
    has_identity_conflict: Annotated[bool | None, Query()] = None,
    search: Annotated[
        str | None,
        Query(
            min_length=2,
            max_length=200,
            description="Text contained in the title, or a DOI in any notation",
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[PublicationSummary]:
    """Stored work records, ordered by OpenAlex ID."""
    filters = PublicationFilter(
        institution_id=institution_id,
        from_year=period.from_year,
        to_year=period.to_year,
        status=status,
        needs_review=needs_review,
        has_identity_conflict=has_identity_conflict,
        search=search.strip() if search else None,
    )
    found = publications.list_publications(filters, limit=limit, offset=offset)
    return Page(
        items=tuple(PublicationSummary.build(item) for item in found),
        total=publications.count(filters),
        limit=limit,
        offset=offset,
    )


@router.get("/{work_id}", responses=NOT_FOUND)
def get_publication(
    work_id: WorkId, publications: PublicationsDep
) -> PublicationDetail:
    """One work record with its field comparisons, issues and identity conflicts."""
    stored = publications.get(work_id)
    evidence = publications.get_evidence(work_id)
    if stored is None or evidence is None:
        raise not_found("publication", work_id)
    return PublicationDetail.build(stored, evidence.reconciliation)


@router.get("/{work_id}/evidence", responses=NOT_FOUND)
def get_publication_evidence(
    work_id: WorkId, publications: PublicationsDep
) -> PublicationEvidence:
    """Original and latest source payloads, external evidence and change history.

    ``sources[].raw`` is the payload exactly as received, as JSON text.
    """
    evidence = publications.get_evidence(work_id)
    if evidence is None:
        raise not_found("publication", work_id)
    return evidence
