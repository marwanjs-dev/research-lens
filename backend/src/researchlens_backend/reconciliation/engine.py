"""Publication-level reconciliation. Pure functions: no network, no storage."""

from collections import Counter, defaultdict
from collections.abc import Sequence

from researchlens_backend.models import (
    CrossrefMetadata,
    ExternalEvidence,
    Publication,
    SourceRetrieval,
)
from researchlens_backend.reconciliation.checks import (
    IngestionScope,
    check_crossref,
    check_publication,
)
from researchlens_backend.reconciliation.fields import (
    compare_doi,
    compare_title,
    compare_year,
)
from researchlens_backend.reconciliation.models import (
    Classification,
    FieldComparison,
    QualityIssue,
    ReconciliationResult,
)

# Most to least severe. The overall status is the most severe one present.
SEVERITY_ORDER: tuple[Classification, ...] = (
    "conflict",
    "invalid",
    "missing",
    "explained_difference",
    "equivalent",
    "match",
)
_IDENTITY_FAILURES: frozenset[Classification] = frozenset(
    {"conflict", "invalid", "missing"}
)


def reconcile_publication(
    publication: Publication,
    retrieval: SourceRetrieval,
    crossref: CrossrefMetadata | None = None,
    external: ExternalEvidence | None = None,
    scope: IngestionScope | None = None,
) -> ReconciliationResult:
    """Compare one OpenAlex publication with its Crossref record.

    Raises:
        ValueError: If ``crossref`` is given without a "retrieved" outcome, or
            the reverse, or ``external`` describes a different DOI.
    """
    if (crossref is not None) != (retrieval.status == "retrieved"):
        raise ValueError("Crossref metadata must be given exactly when retrieved")
    if external is not None and external.doi != publication.doi:
        raise ValueError("External evidence describes a different DOI")

    issues = list(check_publication(publication, scope))

    if crossref is None:
        fields = _unavailable_fields(publication, retrieval)
    else:
        issues.extend(check_crossref(crossref))
        doi = compare_doi(publication, crossref)
        if doi.classification in _IDENTITY_FAILURES:
            # Not the same publication: comparing its metadata would be meaningless.
            reason = "Not compared: the Crossref record is not for this DOI."
            fields = (
                doi,
                _uncompared("title", publication.title, "missing", reason),
                _uncompared(
                    "publication_year", publication.publication_year, "missing", reason
                ),
            )
            if doi.classification == "conflict":
                issues.append(
                    QualityIssue(
                        code="doi_identity_conflict",
                        severity="error",
                        field="doi",
                        message=f"OpenAlex DOI {publication.doi} but Crossref "
                        f"record {crossref.doi}.",
                    )
                )
        else:
            fields = (
                doi,
                compare_title(publication, crossref, external),
                compare_year(publication, crossref, external),
            )
            issues.extend(
                QualityIssue(
                    code="unresolved_conflict",
                    severity="warning",
                    field=field.field,
                    message=field.reason,
                )
                for field in fields
                if field.classification == "conflict"
            )

    return ReconciliationResult(
        publication=publication,
        crossref=retrieval,
        crossref_metadata=crossref,
        fields=fields,
        status=overall_status(publication, retrieval, fields),
        needs_review=any(field.needs_review for field in fields),
        issues=tuple(issues),
    )


def overall_status(
    publication: Publication,
    retrieval: SourceRetrieval,
    fields: Sequence[FieldComparison],
) -> Classification:
    """Derive the single publication-level status. First matching rule wins.

    1. Crossref lookup failed                      -> retrieval_error
    2. No lookup was possible: DOI invalid         -> invalid
       No lookup was possible: DOI missing         -> missing
    3. Crossref has no record for the DOI          -> missing
    4. DOI comparison is conflict/invalid/missing  -> that classification
    5. Otherwise the most severe classification among title and year, in
       SEVERITY_ORDER. DOI notation differences never lower the status.
    """
    if retrieval.status == "error":
        return "retrieval_error"
    if retrieval.status == "not_attempted":
        return "invalid" if publication.doi_status == "invalid" else "missing"
    if retrieval.status == "not_found":
        return "missing"

    by_name = {field.field: field.classification for field in fields}
    if by_name["doi"] in _IDENTITY_FAILURES:
        return by_name["doi"]
    metadata = {by_name["title"], by_name["publication_year"]}
    return next(status for status in SEVERITY_ORDER if status in metadata)


def flag_duplicates(
    results: Sequence[ReconciliationResult],
) -> tuple[ReconciliationResult, ...]:
    """Return the results with dataset-level identifier issues added.

    A repeated OpenAlex ID is an error (the same work ingested twice). A DOI
    shared by several records is a warning, and an OpenAlex ID seen with
    different DOIs is an error.
    """
    id_counts = Counter(result.publication.openalex_id for result in results)
    doi_counts = Counter(
        result.publication.doi for result in results if result.publication.doi
    )
    dois_by_id: defaultdict[str, set[str | None]] = defaultdict(set)
    ids_by_doi: defaultdict[str, set[str]] = defaultdict(set)
    for result in results:
        publication = result.publication
        dois_by_id[publication.openalex_id].add(publication.doi)
        if publication.doi:
            ids_by_doi[publication.doi].add(publication.openalex_id)

    flagged: list[ReconciliationResult] = []
    for result in results:
        publication = result.publication
        extra: list[QualityIssue] = []
        if id_counts[publication.openalex_id] > 1:
            extra.append(
                QualityIssue(
                    code="duplicate_openalex_id",
                    severity="error",
                    field="openalex.id",
                    message=f"{publication.openalex_id} appears "
                    f"{id_counts[publication.openalex_id]} times.",
                )
            )
        if len(dois_by_id[publication.openalex_id]) > 1:
            extra.append(
                QualityIssue(
                    code="conflicting_identifiers",
                    severity="error",
                    field="openalex.doi",
                    message=f"{publication.openalex_id} appears with different DOIs.",
                )
            )
        if publication.doi and doi_counts[publication.doi] > 1:
            works = ", ".join(sorted(ids_by_doi[publication.doi]))
            extra.append(
                QualityIssue(
                    code="duplicate_doi",
                    severity="warning",
                    field="openalex.doi",
                    message=f"DOI {publication.doi} appears "
                    f"{doi_counts[publication.doi]} times (works: {works}).",
                )
            )
        flagged.append(
            result.model_copy(update={"issues": result.issues + tuple(extra)})
            if extra
            else result
        )
    return tuple(flagged)


def _uncompared(
    field: str,
    openalex_value: str | int | None,
    classification: Classification,
    reason: str,
) -> FieldComparison:
    return FieldComparison(
        field=field,
        openalex_value=openalex_value,
        classification=classification,
        reason=reason,
    )


def _unavailable_fields(
    publication: Publication, retrieval: SourceRetrieval
) -> tuple[FieldComparison, ...]:
    """Field results when there is no Crossref record to compare with."""
    classification: Classification
    if retrieval.status == "error":
        classification = "retrieval_error"
        reason = f"Crossref lookup failed: {retrieval.detail or 'unknown error'}."
    elif retrieval.status == "not_found":
        classification = "missing"
        reason = "Crossref has no record for this DOI."
    else:
        classification = "missing"
        reason = "No Crossref lookup was possible without a valid DOI."

    doi_classification: Classification = classification
    doi_reason = reason
    if retrieval.status == "not_attempted":
        if publication.doi_status == "invalid":
            doi_classification, doi_reason = "invalid", "The OpenAlex DOI is malformed."
        elif publication.doi_status == "missing":
            doi_reason = "OpenAlex has no DOI for this publication."

    return (
        FieldComparison(
            field="doi",
            openalex_value=publication.raw_doi,
            openalex_normalized=publication.doi,
            classification=doi_classification,
            reason=doi_reason,
            needs_review=doi_classification == "invalid",
        ),
        _uncompared("title", publication.title, classification, reason),
        _uncompared(
            "publication_year", publication.publication_year, classification, reason
        ),
    )
