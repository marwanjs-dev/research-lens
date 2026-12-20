"""MongoDB repositories: the only code that reads or writes the database."""

from researchlens_backend.repositories.ingestion_runs import (
    IngestionRunRepository,
    RunStateError,
)
from researchlens_backend.repositories.institutions import InstitutionRepository
from researchlens_backend.repositories.models import (
    CrossrefOutcomes,
    IdentityConflict,
    IngestionCounters,
    IngestionRun,
    PublicationEvidence,
    PublicationFilter,
    PublicationRecord,
    PublicationVersion,
    Rejection,
    RetrievalStop,
    RunStatus,
    SourceFailure,
    SourceRecord,
    StoredInstitution,
    StoredPublication,
    UpsertOutcome,
)
from researchlens_backend.repositories.persistence import store_batch
from researchlens_backend.repositories.publications import PublicationRepository

__all__ = [
    "CrossrefOutcomes",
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
    "Rejection",
    "RetrievalStop",
    "RunStateError",
    "RunStatus",
    "SourceFailure",
    "SourceRecord",
    "StoredInstitution",
    "StoredPublication",
    "UpsertOutcome",
    "store_batch",
]
