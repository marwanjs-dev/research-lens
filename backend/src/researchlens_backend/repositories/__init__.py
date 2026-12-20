"""MongoDB repositories: the only code that reads or writes the database."""

from researchlens_backend.repositories.ingestion_runs import (
    IngestionRunRepository,
    RunStateError,
)
from researchlens_backend.repositories.institutions import InstitutionRepository
from researchlens_backend.repositories.models import (
    IdentityConflict,
    IngestionCounters,
    IngestionRun,
    PublicationEvidence,
    PublicationFilter,
    PublicationRecord,
    PublicationVersion,
    SourceFailure,
    SourceRecord,
    StoredInstitution,
    StoredPublication,
    UpsertOutcome,
)
from researchlens_backend.repositories.persistence import store_batch
from researchlens_backend.repositories.publications import PublicationRepository

__all__ = [
    "IdentityConflict",
    "IngestionCounters",
    "IngestionRun",
    "IngestionRunRepository",
    "InstitutionRepository",
    "PublicationEvidence",
    "PublicationFilter",
    "PublicationRecord",
    "PublicationRepository",
    "PublicationVersion",
    "RunStateError",
    "SourceFailure",
    "SourceRecord",
    "StoredInstitution",
    "StoredPublication",
    "UpsertOutcome",
    "store_batch",
]
