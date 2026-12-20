"""Aggregate reconciliation results into a QualityReport. Pure function."""

from collections import Counter
from collections.abc import Iterable, Sequence

from researchlens_backend.reconciliation.models import (
    CLASSIFICATIONS,
    Classification,
    ClassificationCounts,
    FieldSummary,
    IssueCount,
    QualityReport,
    ReconciliationResult,
    Severity,
)

FIELDS = ("doi", "title", "publication_year")


def build_quality_report(
    results: Sequence[ReconciliationResult], *, records_rejected: int = 0
) -> QualityReport:
    """Summarize a dataset.

    ``records_rejected`` is the number of raw records that could not be
    normalized at all and therefore have no result.

    Denominators:
    - Record-level counts (DOI states, Crossref outcomes, ``status_counts``)
      each partition ``records_reconciled``: every record is counted once.
    - Field rates use ``compared``: the records where both sources supplied a
      usable value for that field.
    - Issue counts are not exclusive: one record can appear under many codes.
    """
    publications = [result.publication for result in results]
    doi_states = Counter(publication.doi_status for publication in publications)
    retrievals = Counter(result.crossref.status for result in results)
    unique_ids = len({publication.openalex_id for publication in publications})
    unique_dois = len({p.doi for p in publications if p.doi is not None})

    return QualityReport(
        records_processed=len(results) + records_rejected,
        records_rejected=records_rejected,
        records_reconciled=len(results),
        unique_openalex_ids=unique_ids,
        unique_dois=unique_dois,
        duplicate_openalex_id_records=len(results) - unique_ids,
        duplicate_doi_records=doi_states["valid"] - unique_dois,
        doi_valid=doi_states["valid"],
        doi_missing=doi_states["missing"],
        doi_invalid=doi_states["invalid"],
        crossref_retrieved=retrievals["retrieved"],
        crossref_not_found=retrievals["not_found"],
        crossref_errors=retrievals["error"],
        crossref_not_attempted=retrievals["not_attempted"],
        status_counts=_counts(result.status for result in results),
        needs_review=sum(result.needs_review for result in results),
        records_with_errors=_records_with(results, "error"),
        records_with_warnings=_records_with(results, "warning"),
        fields=tuple(_field_summary(results, field) for field in FIELDS),
        issues=_issue_counts(results),
    )


def _counts(classifications: Iterable[Classification]) -> ClassificationCounts:
    tally = Counter(classifications)
    return ClassificationCounts(**{name: tally[name] for name in CLASSIFICATIONS})


def _field_summary(results: Sequence[ReconciliationResult], field: str) -> FieldSummary:
    counts = _counts(result.field(field).classification for result in results)
    agreed = counts.match + counts.equivalent
    compared = agreed + counts.explained_difference + counts.conflict
    return FieldSummary(
        field=field,
        counts=counts,
        compared=compared,
        agreement_rate=agreed / compared if compared else None,
        unresolved_rate=counts.conflict / compared if compared else None,
    )


def _records_with(results: Sequence[ReconciliationResult], severity: Severity) -> int:
    return sum(
        any(issue.severity == severity for issue in result.issues) for result in results
    )


def _issue_counts(results: Sequence[ReconciliationResult]) -> tuple[IssueCount, ...]:
    occurrences: Counter[tuple[Severity, str]] = Counter()
    records: Counter[tuple[Severity, str]] = Counter()
    for result in results:
        keys = [(issue.severity, issue.code) for issue in result.issues]
        occurrences.update(keys)
        records.update(set(keys))
    return tuple(
        IssueCount(
            code=code,
            severity=severity,
            records=records[severity, code],
            occurrences=occurrences[severity, code],
        )
        for severity, code in sorted(occurrences)
    )
