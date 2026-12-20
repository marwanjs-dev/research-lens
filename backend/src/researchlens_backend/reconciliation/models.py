from typing import Literal

from researchlens_backend.models import (
    CrossrefMetadata,
    Publication,
    SourceRetrieval,
)
from researchlens_backend.models.publication import CanonicalModel

Classification = Literal[
    "match",
    "equivalent",
    "explained_difference",
    "conflict",
    "missing",
    "invalid",
    "retrieval_error",
]
Severity = Literal["error", "warning"]

CLASSIFICATIONS: tuple[Classification, ...] = (
    "match",
    "equivalent",
    "explained_difference",
    "conflict",
    "missing",
    "invalid",
    "retrieval_error",
)


class Evidence(CanonicalModel):
    """One fact that supports, or adds context to, a classification."""

    source: str
    description: str
    value: str | None = None


class FieldComparison(CanonicalModel):
    """How one field compares between OpenAlex and Crossref."""

    field: str
    openalex_value: str | int | None = None
    crossref_value: str | int | None = None
    openalex_normalized: str | int | None = None
    crossref_normalized: str | int | None = None
    classification: Classification
    reason: str
    evidence: tuple[Evidence, ...] = ()
    needs_review: bool = False


class QualityIssue(CanonicalModel):
    """A data quality finding. Errors are failed validations; warnings are not."""

    code: str
    severity: Severity
    field: str | None = None
    message: str


class ReconciliationResult(CanonicalModel):
    """Everything known about one publication after comparing the sources.

    ``status`` is one mutually exclusive outcome per publication; ``fields``
    and ``issues`` keep every individual finding, so several problems on one
    publication all remain visible.
    """

    publication: Publication
    crossref: SourceRetrieval
    crossref_metadata: CrossrefMetadata | None = None
    fields: tuple[FieldComparison, ...]
    status: Classification
    needs_review: bool
    issues: tuple[QualityIssue, ...] = ()

    def field(self, name: str) -> FieldComparison:
        return next(item for item in self.fields if item.field == name)


class ClassificationCounts(CanonicalModel):
    """How many items fell into each classification."""

    match: int = 0
    equivalent: int = 0
    explained_difference: int = 0
    conflict: int = 0
    missing: int = 0
    invalid: int = 0
    retrieval_error: int = 0

    @property
    def total(self) -> int:
        return sum(getattr(self, name) for name in CLASSIFICATIONS)


class FieldSummary(CanonicalModel):
    """Field-level statistics for one field across all reconciled records.

    ``compared`` counts records where both sources supplied a usable value
    (match + equivalent + explained_difference + conflict); it is the
    denominator of both rates. A rate is None when nothing was compared.
    """

    field: str
    counts: ClassificationCounts
    compared: int
    agreement_rate: float | None
    unresolved_rate: float | None


class IssueCount(CanonicalModel):
    """``records`` have at least one issue with this code; ``occurrences`` total."""

    code: str
    severity: Severity
    records: int
    occurrences: int


class QualityReport(CanonicalModel):
    """Aggregated statistics for one reconciled dataset.

    Record-level numbers count publications; ``fields`` holds field-level
    numbers. See docs/milestone-reconciliation-engine.md for every formula.
    """

    records_processed: int
    records_rejected: int
    records_reconciled: int

    unique_openalex_ids: int
    unique_dois: int
    duplicate_openalex_id_records: int
    duplicate_doi_records: int

    doi_valid: int
    doi_missing: int
    doi_invalid: int

    crossref_retrieved: int
    crossref_not_found: int
    crossref_errors: int
    crossref_not_attempted: int

    status_counts: ClassificationCounts
    needs_review: int
    records_with_errors: int
    records_with_warnings: int

    fields: tuple[FieldSummary, ...]
    issues: tuple[IssueCount, ...]
