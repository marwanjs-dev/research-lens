"""Single-record data quality checks."""

from collections.abc import Callable

import pytest

from researchlens_backend.models import (
    Author,
    CrossrefMetadata,
    Institution,
    PartialDate,
    Publication,
)
from researchlens_backend.normalization import normalize_crossref, normalize_openalex
from researchlens_backend.reconciliation import (
    IngestionScope,
    QualityIssue,
    check_crossref,
    check_publication,
)

MakePublication = Callable[..., Publication]


def summary(issues: tuple[QualityIssue, ...]) -> list[tuple[str, str, str | None]]:
    return [(issue.severity, issue.code, issue.field) for issue in issues]


def test_complete_publication_has_no_issues(make_publication: MakePublication) -> None:
    scope = IngestionScope(institution_id="I91712215", year=2025)

    assert check_publication(make_publication()) == ()
    assert check_publication(make_publication(), scope) == ()


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        (
            {"doi": None, "doi_status": "missing", "raw_doi": None},
            ("warning", "missing_doi", "openalex.doi"),
        ),
        ({"title": None}, ("warning", "missing_title", "openalex.title")),
        (
            {"publication_year": None},
            ("warning", "missing_publication_year", "openalex.publication_year"),
        ),
        ({"source": None}, ("warning", "missing_source", "openalex.source")),
        ({"authors": ()}, ("warning", "missing_authors", "openalex.authors")),
        (
            {"authors": (Author(name="No Affiliation"),)},
            ("warning", "missing_affiliations", "openalex.authors"),
        ),
        ({"topics": ()}, ("warning", "missing_topics", "openalex.topics")),
        (
            {"publication_date": PartialDate(year=2024, month=12, day=30)},
            ("warning", "inconsistent_publication_year", "openalex.publication_year"),
        ),
        (
            {"raw_doi": "see https://doi.org/10.5555/abc"},
            ("warning", "suspicious_doi", "openalex.doi"),
        ),
        (
            {"doi": None, "doi_status": "invalid", "raw_doi": "abc"},
            ("error", "invalid_doi", "openalex.doi"),
        ),
    ],
)
def test_each_problem_is_reported_once_with_its_severity(
    make_publication: MakePublication,
    overrides: dict[str, object],
    expected: tuple[str, str, str],
) -> None:
    assert summary(check_publication(make_publication(**overrides))) == [expected]


@pytest.mark.parametrize(
    "raw_doi",
    [
        "10.5555/abc",
        "https://doi.org/10.5555/abc",
        "HTTP://DX.DOI.ORG/10.5555/ABC",
        "doi:10.5555/abc",
        "  https://doi.org/10.5555/abc ",
    ],
)
def test_ordinary_doi_notations_are_not_suspicious(
    make_publication: MakePublication, raw_doi: str
) -> None:
    assert check_publication(make_publication(raw_doi=raw_doi)) == ()


def test_missing_date_alone_is_not_an_issue(make_publication: MakePublication) -> None:
    assert check_publication(make_publication(publication_date=None)) == ()


@pytest.mark.parametrize("citation_count", [0, None, 250_000])
def test_citation_counts_are_never_flagged(
    make_publication: MakePublication, citation_count: int | None
) -> None:
    # Unknown, zero and exceptionally high counts are all legitimate.
    assert check_publication(make_publication(citation_count=citation_count)) == ()


def test_unusable_source_values_are_errors() -> None:
    publication = normalize_openalex(
        {
            "id": "W1",
            "doi": "nonsense",
            "display_name": "A title",
            "publication_year": 2025,
            "cited_by_count": -1,
            "publication_date": "2025-02-30",
            "authorships": [
                {
                    "author": {"id": "A1", "orcid": "bad"},
                    "institutions": [{"id": "I1"}],
                }
            ],
            "topics": [{"id": "T1"}],
            "primary_location": {"raw_source_name": "Journal"},
        }
    )

    assert summary(check_publication(publication)) == [
        ("error", "invalid_doi", "openalex.doi"),
        ("error", "invalid_value", "openalex.publication_date"),
        ("error", "invalid_value", "openalex.cited_by_count"),
        ("error", "invalid_value", "openalex.authorships[0].author.orcid"),
    ]
    # Still a usable record.
    assert publication.title == "A title"
    assert len(publication.authors) == 1


def test_incomplete_record_collects_every_warning() -> None:
    publication = normalize_openalex({"id": "W1"})

    assert summary(check_publication(publication)) == [
        ("warning", "missing_doi", "openalex.doi"),
        ("warning", "missing_title", "openalex.title"),
        ("warning", "missing_publication_year", "openalex.publication_year"),
        ("warning", "missing_source", "openalex.source"),
        ("warning", "missing_authors", "openalex.authors"),
        ("warning", "missing_topics", "openalex.topics"),
    ]


@pytest.mark.parametrize(
    ("year", "scope_year", "flagged"),
    [(2025, 2025, False), (2024, 2025, True), (2026, 2025, True), (None, 2025, False)],
)
def test_year_scope_uses_the_openalex_year(
    make_publication: MakePublication,
    year: int | None,
    scope_year: int,
    flagged: bool,
) -> None:
    publication = make_publication(publication_year=year, publication_date=None)

    codes = [
        issue.code
        for issue in check_publication(publication, IngestionScope(year=scope_year))
    ]

    assert ("publication_year_out_of_scope" in codes) is flagged


@pytest.mark.parametrize(
    ("institution_ids", "flagged"),
    [
        (("I91712215",), False),
        (("I1", "I91712215"), False),
        (("I1", "I2"), True),
        ((), True),
    ],
)
def test_institution_scope(
    make_publication: MakePublication, institution_ids: tuple[str, ...], flagged: bool
) -> None:
    authors = (
        Author(name="Somebody"),
        Author(
            name="Somebody Else",
            institutions=tuple(Institution(openalex_id=i) for i in institution_ids),
        ),
    )

    issues = check_publication(
        make_publication(authors=authors), IngestionScope(institution_id="I91712215")
    )

    assert (
        ("warning", "no_institution_association", "openalex.authors") in summary(issues)
    ) is flagged


def test_scope_checks_are_skipped_without_a_scope(
    make_publication: MakePublication,
) -> None:
    publication = make_publication(publication_year=1999, publication_date=None)

    assert check_publication(publication) == ()
    assert check_publication(publication, IngestionScope()) == ()


def test_crossref_issues_are_errors() -> None:
    metadata = normalize_crossref(
        {
            "DOI": "10.5555/abc",
            "title": "not a list",
            "published-print": {"date-parts": [[2025, 2, 30]]},
        }
    )

    assert summary(check_crossref(metadata)) == [
        ("error", "invalid_value", "crossref.title"),
        ("error", "invalid_value", "crossref.published-print"),
    ]
    assert check_crossref(CrossrefMetadata(doi="10.5555/abc")) == ()
