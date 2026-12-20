"""Data quality checks on single publications. Pure functions.

Errors are values that failed validation. Warnings are absent or suspicious
metadata. Neither removes a record: an incomplete record is still usable.
"""

from researchlens_backend.models import CrossrefMetadata, Publication
from researchlens_backend.models.publication import CanonicalModel
from researchlens_backend.reconciliation.models import QualityIssue

_DOI_PREFIXES = (
    "",
    "doi:",
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
)


class IngestionScope(CanonicalModel):
    """What was requested from OpenAlex: one institution and one year.

    ``year`` is compared with OpenAlex's ``publication_year`` only, because
    that is the field the OpenAlex filter selects on. A different Crossref
    year is a field comparison result, not a scope violation.
    """

    institution_id: str | None = None
    year: int | None = None
    # Last year of a requested range; None means the single year ``year``.
    to_year: int | None = None


def check_publication(
    publication: Publication, scope: IngestionScope | None = None
) -> tuple[QualityIssue, ...]:
    """Return every data quality issue found on one OpenAlex publication."""
    issues: list[QualityIssue] = []

    def warn(code: str, field: str, message: str) -> None:
        issues.append(
            QualityIssue(code=code, severity="warning", field=field, message=message)
        )

    if publication.doi_status == "invalid":
        issues.append(
            QualityIssue(
                code="invalid_doi",
                severity="error",
                field="openalex.doi",
                message=f"Malformed DOI: {publication.raw_doi!r}",
            )
        )
    for issue in publication.issues:
        if issue.field == "doi":
            continue
        issues.append(
            QualityIssue(
                code="invalid_value",
                severity="error",
                field=f"openalex.{issue.field}",
                message=f"{issue.problem}: {issue.raw_value}",
            )
        )

    if publication.doi_status == "missing":
        warn("missing_doi", "openalex.doi", "No DOI.")
    if publication.title is None:
        warn("missing_title", "openalex.title", "No title.")
    if publication.publication_year is None:
        warn("missing_publication_year", "openalex.publication_year", "No year.")
    if publication.source is None:
        warn("missing_source", "openalex.source", "No journal or source.")
    if not publication.authors:
        warn("missing_authors", "openalex.authors", "No authors.")
    elif not any(author.institutions for author in publication.authors):
        warn(
            "missing_affiliations",
            "openalex.authors",
            "No author has an institutional affiliation.",
        )
    if not publication.topics:
        warn("missing_topics", "openalex.topics", "No research topics.")

    year, date = publication.publication_year, publication.publication_date
    if year is not None and date is not None and date.year != year:
        warn(
            "inconsistent_publication_year",
            "openalex.publication_year",
            f"publication_year {year} disagrees with publication_date {date}.",
        )

    if publication.doi is not None and publication.raw_doi is not None:
        written = publication.raw_doi.strip().lower()
        if written not in {prefix + publication.doi for prefix in _DOI_PREFIXES}:
            warn(
                "suspicious_doi",
                "openalex.doi",
                f"The DOI was extracted from surrounding text: {publication.raw_doi!r}",
            )

    if scope is not None:
        last_year = scope.to_year if scope.to_year is not None else scope.year
        if (
            scope.year is not None
            and last_year is not None
            and year is not None
            and not scope.year <= year <= last_year
        ):
            warn(
                "publication_year_out_of_scope",
                "openalex.publication_year",
                f"OpenAlex publication_year {year} is outside the requested "
                f"year {scope.year}.",
            )
        if scope.institution_id is not None and not any(
            institution.openalex_id == scope.institution_id
            for author in publication.authors
            for institution in author.institutions
        ):
            warn(
                "no_institution_association",
                "openalex.authors",
                f"No author is affiliated with {scope.institution_id}.",
            )

    return tuple(issues)


def check_crossref(metadata: CrossrefMetadata) -> tuple[QualityIssue, ...]:
    """Return an error for every unusable value in a Crossref record."""
    return tuple(
        QualityIssue(
            code="invalid_value",
            severity="error",
            field=f"crossref.{issue.field}",
            message=f"{issue.problem}: {issue.raw_value}",
        )
        for issue in metadata.issues
    )
