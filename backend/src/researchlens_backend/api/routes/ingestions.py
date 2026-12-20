from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status
from pydantic import ValidationError

from researchlens_backend.api.dependencies import (
    IngestionDep,
    InstitutionIdQuery,
    RunsDep,
)
from researchlens_backend.api.errors import (
    ERROR_RESPONSES,
    NOT_FOUND,
    SOURCE_ERRORS,
    ApiError,
    ErrorResponse,
    invalid,
    not_found,
)
from researchlens_backend.api.schemas import IngestionCreate, Page
from researchlens_backend.core.config import settings
from researchlens_backend.repositories import IngestionRun
from researchlens_backend.services.ingestion import IngestionReport, IngestionRequest

router = APIRouter(prefix="/ingestions", tags=["ingestions"], responses=ERROR_RESPONSES)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses={
        **SOURCE_ERRORS,
        404: {
            "model": ErrorResponse,
            "description": "OpenAlex has no such institution",
        },
        409: {"model": ErrorResponse, "description": "The name matches several"},
    },
)
def create_ingestion(
    body: IngestionCreate, service: IngestionDep, response: Response
) -> IngestionReport:
    """Run an ingestion and return its report when it has finished.

    The request blocks until the run has ended; it is never answered early.
    201 means a run was recorded, not that it succeeded: read ``run.status``
    ("completed", "partially_completed" or "failed"). Errors (404, 409, 422,
    502, 503) mean no run was completed by this request.
    """
    if body.limit > settings.api_max_ingestion_records:
        raise invalid(
            f"at most {settings.api_max_ingestion_records} records per request",
            "body.limit",
        )
    institution_id = body.institution_id
    if body.institution_name is not None:
        institution_id = service.select_institution(
            body.institution_name.strip()
        ).openalex_id
    try:
        request = IngestionRequest(
            institution_id=institution_id or "",
            from_year=body.from_year,
            to_year=body.from_year if body.to_year is None else body.to_year,
            limit=body.limit,
        )
    except ValidationError as exc:
        details = [
            {
                "location": ".".join(["body", *(str(part) for part in error["loc"])]),
                "message": error["msg"],
            }
            for error in exc.errors()
        ]
        raise ApiError(
            422, "invalid_request", "The request is not valid.", details
        ) from None
    report = service.run(request)
    response.headers["Location"] = f"/ingestions/{report.run.run_id}"
    return report


@router.get("")
def list_ingestions(
    runs: RunsDep,
    institution_id: InstitutionIdQuery,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[IngestionRun]:
    """Ingestion runs, newest first."""
    return Page(
        items=runs.list_runs(institution_id=institution_id, limit=limit, offset=offset),
        total=runs.count(institution_id=institution_id),
        limit=limit,
        offset=offset,
    )


@router.get("/{run_id}", responses=NOT_FOUND)
def get_ingestion(
    run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")], runs: RunsDep
) -> IngestionRun:
    """One run: request, status, counters and failures."""
    run = runs.get(run_id)
    if run is None:
        raise not_found("ingestion run", run_id)
    return run
