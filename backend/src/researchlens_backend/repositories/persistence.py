"""Store one batch of prepared publication records as one ingestion run.

This is the storage half of ingestion only: it receives records that were
already retrieved, normalised and reconciled. Fetching them is a later
milestone.
"""

import logging
from collections.abc import Sequence

from pymongo.errors import PyMongoError

from researchlens_backend.models import Institution
from researchlens_backend.repositories.ingestion_runs import IngestionRunRepository
from researchlens_backend.repositories.institutions import InstitutionRepository
from researchlens_backend.repositories.models import (
    IngestionCounters,
    IngestionRun,
    PublicationRecord,
    SourceFailure,
)
from researchlens_backend.repositories.publications import PublicationRepository

logger = logging.getLogger(__name__)


def store_batch(
    records: Sequence[PublicationRecord],
    *,
    institution: Institution,
    institutions: InstitutionRepository,
    publications: PublicationRepository,
    runs: IngestionRunRepository,
    year: int | None = None,
    record_limit: int | None = None,
    invalid: int = 0,
    source_failures: Sequence[SourceFailure] = (),
) -> IngestionRun:
    """Store ``records`` for ``institution`` and return the finished run.

    ``invalid`` is the number of retrieved records that were rejected before
    they became a PublicationRecord. A record whose OpenAlex ID already
    appeared earlier in the batch is counted as a duplicate and skipped.

    If the database fails part-way, the run is marked "partially_completed"
    (or "failed" when nothing was stored); the records that were not stored
    are counted as persistence failures. Records stored before the failure
    stay stored; repeating the batch later is safe because storing is
    idempotent. If even the run itself cannot be written, the database error
    is raised.
    """
    institutions.upsert(institution)
    run = runs.create(institution.openalex_id, year=year, record_limit=record_limit)

    counts = {"inserted": 0, "updated": 0, "unchanged": 0}
    stored: dict[str, None] = {}  # insertion-ordered set
    duplicate_ids: list[str] = []
    error: str | None = None

    for record in records:
        openalex_id = record.publication.openalex_id
        if openalex_id in stored:
            duplicate_ids.append(openalex_id)
            logger.warning(
                "duplicate_input run_id=%s openalex_id=%s", run.run_id, openalex_id
            )
            continue
        try:
            outcome = publications.upsert(
                record, institution_id=institution.openalex_id, run_id=run.run_id
            )
        except PyMongoError as exc:
            error = f"{type(exc).__name__} while storing {openalex_id}"
            logger.error(
                "database_failure run_id=%s openalex_id=%s error=%s",
                run.run_id,
                openalex_id,
                type(exc).__name__,
            )
            break
        stored[openalex_id] = None
        counts[outcome.action] += 1

    try:
        conflicts = publications.identity_conflicts(list(stored))
        involved = {conflict.openalex_id for conflict in conflicts}
        runs.record_progress(
            run.run_id,
            IngestionCounters(
                retrieved=len(records) + invalid,
                normalized=len(records),
                processed=len(stored),
                persistence_failures=len(
                    {record.publication.openalex_id for record in records}
                    - stored.keys()
                )
                if error
                else 0,
                duplicates=len(duplicate_ids),
                invalid=invalid,
                identity_conflicts=len(involved),
                **counts,
            ),
            duplicate_ids=duplicate_ids,
            identity_conflicts=conflicts,
            source_failures=source_failures,
        )
        if error is None:
            return runs.mark_completed(run.run_id)
        if stored:
            return runs.mark_partially_completed(run.run_id, error)
        return runs.mark_failed(run.run_id, error)
    except PyMongoError as exc:
        logger.error(
            "ingestion_run_not_finalised run_id=%s error=%s",
            run.run_id,
            type(exc).__name__,
        )
        raise
