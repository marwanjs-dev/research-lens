"""Publication-level reconciliation, with hand-written expected outcomes."""

from collections.abc import Callable
from typing import Any

import pytest

from researchlens_backend.models import (
    CrossrefMetadata,
    ExternalEvidence,
    PartialDate,
    Publication,
    SourceRetrieval,
)
from researchlens_backend.normalization import (
    normalize_crossref,
    normalize_openalex,
    normalize_pubmed,
)
from researchlens_backend.reconciliation import (
    FieldComparison,
    IngestionScope,
    ReconciliationResult,
    flag_duplicates,
    overall_status,
    reconcile_publication,
)

MakePublication = Callable[..., Publication]
MakeCrossref = Callable[..., CrossrefMetadata]
RecordLoader = Callable[[str, str], dict[str, Any]]

DOIS = [
    "10.1016/j.physrep.2025.11.001",
    "10.1056/nejmoa2515458",
    "10.1001/jama.2025.3833",
    "10.1016/j.jacc.2025.07.049",
    "10.1038/s41746-025-01583-5",
]


def lookup(status: str, detail: str | None = None) -> SourceRetrieval:
    return SourceRetrieval.model_validate(
        {"source": "crossref", "status": status, "detail": detail}
    )


def classifications(result: ReconciliationResult) -> dict[str, str]:
    return {field.field: field.classification for field in result.fields}


def issue_codes(result: ReconciliationResult) -> list[str]:
    return [issue.code for issue in result.issues]


def test_identical_metadata(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    publication = make_publication(raw_doi="10.5555/abc")

    result = reconcile_publication(publication, retrieved, make_crossref())

    assert classifications(result) == {
        "doi": "match",
        "title": "match",
        "publication_year": "match",
    }
    assert result.status == "match"
    assert result.needs_review is False
    assert result.issues == ()
    # The full records travel with the result for later analytics.
    assert result.publication is publication
    assert result.publication.citation_count == 4
    assert result.publication.authors[0].institutions[0].openalex_id == "I91712215"
    assert result.publication.topics[0].name == "Things"


def test_doi_notation_does_not_lower_the_overall_status(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    result = reconcile_publication(make_publication(), retrieved, make_crossref())

    assert result.field("doi").classification == "equivalent"
    assert result.status == "match"


def test_citation_counts_are_not_compared(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    result = reconcile_publication(
        make_publication(citation_count=250_000), retrieved, make_crossref()
    )

    assert [field.field for field in result.fields] == [
        "doi",
        "title",
        "publication_year",
    ]
    assert result.status == "match"
    assert result.issues == ()


def field(name: str, classification: str) -> FieldComparison:
    return FieldComparison.model_validate(
        {"field": name, "classification": classification, "reason": "test"}
    )


STATUS_CASES = [
    # retrieval, DOI status, DOI, title, year -> overall status
    ("retrieved", "valid", "match", "match", "match", "match"),
    ("retrieved", "valid", "equivalent", "match", "match", "match"),
    ("retrieved", "valid", "equivalent", "equivalent", "match", "equivalent"),
    (
        "retrieved",
        "valid",
        "match",
        "match",
        "explained_difference",
        "explained_difference",
    ),
    (
        "retrieved",
        "valid",
        "match",
        "equivalent",
        "explained_difference",
        "explained_difference",
    ),
    ("retrieved", "valid", "match", "missing", "match", "missing"),
    ("retrieved", "valid", "match", "missing", "explained_difference", "missing"),
    ("retrieved", "valid", "match", "invalid", "missing", "invalid"),
    ("retrieved", "valid", "match", "conflict", "match", "conflict"),
    ("retrieved", "valid", "match", "explained_difference", "conflict", "conflict"),
    ("retrieved", "valid", "match", "conflict", "invalid", "conflict"),
    ("retrieved", "valid", "match", "missing", "conflict", "conflict"),
    ("retrieved", "valid", "conflict", "missing", "missing", "conflict"),
    ("retrieved", "invalid", "invalid", "missing", "missing", "invalid"),
    ("not_found", "valid", "missing", "missing", "missing", "missing"),
    ("not_attempted", "missing", "missing", "missing", "missing", "missing"),
    ("not_attempted", "invalid", "invalid", "missing", "missing", "invalid"),
    (
        "error",
        "valid",
        "retrieval_error",
        "retrieval_error",
        "retrieval_error",
        "retrieval_error",
    ),
]


@pytest.mark.parametrize(
    ("retrieval", "doi_status", "doi", "title", "year", "expected"), STATUS_CASES
)
def test_overall_status_rules(
    make_publication: MakePublication,
    retrieval: str,
    doi_status: str,
    doi: str,
    title: str,
    year: str,
    expected: str,
) -> None:
    publication = make_publication(
        doi="10.5555/abc" if doi_status == "valid" else None, doi_status=doi_status
    )
    fields = (
        field("doi", doi),
        field("title", title),
        field("publication_year", year),
    )

    assert overall_status(publication, lookup(retrieval), fields) == expected


def test_crossref_not_found(make_publication: MakePublication) -> None:
    result = reconcile_publication(make_publication(), lookup("not_found"))

    assert result.crossref.status == "not_found"
    assert classifications(result) == {
        "doi": "missing",
        "title": "missing",
        "publication_year": "missing",
    }
    assert result.status == "missing"
    assert result.needs_review is False
    assert result.field("title").reason == "Crossref has no record for this DOI."
    # The OpenAlex side is still reported.
    assert result.field("title").openalex_value == "A study of things"
    assert result.field("title").crossref_value is None


def test_retrieval_failure_is_not_reported_as_missing_metadata(
    make_publication: MakePublication,
) -> None:
    result = reconcile_publication(
        make_publication(), lookup("error", "ConnectTimeout")
    )

    assert result.crossref.status == "error"
    assert set(classifications(result).values()) == {"retrieval_error"}
    assert result.status == "retrieval_error"
    assert result.needs_review is False
    assert "ConnectTimeout" in result.field("doi").reason
    assert issue_codes(result) == []


def test_missing_doi(make_publication: MakePublication) -> None:
    publication = make_publication(doi=None, doi_status="missing", raw_doi=None)

    result = reconcile_publication(publication, lookup("not_attempted"))

    assert result.status == "missing"
    assert result.field("doi").classification == "missing"
    assert result.field("doi").reason == "OpenAlex has no DOI for this publication."
    assert result.needs_review is False
    assert issue_codes(result) == ["missing_doi"]


def test_invalid_doi(make_publication: MakePublication) -> None:
    publication = make_publication(doi=None, doi_status="invalid", raw_doi="abc")

    result = reconcile_publication(publication, lookup("not_attempted"))

    assert result.status == "invalid"
    assert result.field("doi").classification == "invalid"
    assert result.field("doi").openalex_value == "abc"
    assert result.field("title").classification == "missing"
    assert result.needs_review is True
    assert [(i.code, i.severity) for i in result.issues] == [("invalid_doi", "error")]


def test_wrong_crossref_record_is_never_compared(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    other = make_crossref(
        doi="10.5555/other", raw_doi="10.5555/other", title="A study of things"
    )

    result = reconcile_publication(make_publication(), retrieved, other)

    assert result.status == "conflict"
    assert result.needs_review is True
    assert result.field("doi").classification == "conflict"
    # Identical titles must not be reported as agreeing across two publications.
    for name in ("title", "publication_year"):
        assert result.field(name).classification == "missing"
        assert result.field(name).crossref_value is None
        assert "not for this DOI" in result.field(name).reason
    assert [(i.code, i.severity) for i in result.issues] == [
        ("doi_identity_conflict", "error")
    ]


def test_multiple_simultaneous_issues_are_all_reported(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    publication = make_publication(
        title="An entirely different title",
        publication_year=2024,
        publication_date=PartialDate(year=2023, month=12),
        topics=(),
        source=None,
    )
    crossref = make_crossref(subtitle="Ignored")

    result = reconcile_publication(
        publication,
        retrieved,
        crossref,
        scope=IngestionScope(institution_id="I999", year=2025),
    )

    assert classifications(result) == {
        "doi": "equivalent",
        "title": "conflict",
        "publication_year": "conflict",
    }
    assert result.status == "conflict"
    assert result.needs_review is True
    assert sorted(issue_codes(result)) == [
        "inconsistent_publication_year",
        "missing_source",
        "missing_topics",
        "no_institution_association",
        "publication_year_out_of_scope",
        "unresolved_conflict",
        "unresolved_conflict",
    ]
    assert [i.field for i in result.issues if i.code == "unresolved_conflict"] == [
        "title",
        "publication_year",
    ]


def test_invalid_metadata_from_both_sources() -> None:
    publication = normalize_openalex(
        {
            "id": "W1",
            "doi": "10.5555/abc",
            "display_name": "A title",
            "publication_year": "2025",
            "cited_by_count": -3,
        }
    )
    crossref = normalize_crossref(
        {
            "DOI": "10.5555/abc",
            "title": "A title",
            "published": {"date-parts": [[2025, 13]]},
        }
    )

    result = reconcile_publication(publication, lookup("retrieved"), crossref)

    assert classifications(result) == {
        "doi": "match",
        "title": "invalid",
        "publication_year": "invalid",
    }
    assert result.status == "invalid"
    assert result.needs_review is True
    assert sorted(
        (i.severity, i.code, i.field) for i in result.issues if i.severity == "error"
    ) == [
        ("error", "invalid_value", "crossref.published"),
        ("error", "invalid_value", "crossref.title"),
        ("error", "invalid_value", "openalex.cited_by_count"),
        ("error", "invalid_value", "openalex.publication_year"),
    ]
    # Invalid values do not discard the record.
    assert result.publication.title == "A title"


def test_inconsistent_arguments_are_rejected(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    with pytest.raises(ValueError, match="exactly when retrieved"):
        reconcile_publication(make_publication(), retrieved)
    with pytest.raises(ValueError, match="exactly when retrieved"):
        reconcile_publication(make_publication(), lookup("not_found"), make_crossref())
    with pytest.raises(ValueError, match="different DOI"):
        reconcile_publication(
            make_publication(),
            retrieved,
            make_crossref(),
            ExternalEvidence(doi="10.5555/other", source="pubmed"),
        )


@pytest.mark.parametrize("doi", DOIS)
@pytest.mark.parametrize("evidence", ["without_evidence", "with_pubmed"])
def test_real_records_match_the_curated_outcomes(
    doi: str,
    evidence: str,
    real_record: RecordLoader,
    pubmed_summaries: dict[str, dict[str, Any] | None],
    expected_reconciliation: dict[str, Any],
    retrieved: SourceRetrieval,
) -> None:
    expected = expected_reconciliation[doi][evidence]
    summary = pubmed_summaries[doi] if evidence == "with_pubmed" else None

    result = reconcile_publication(
        normalize_openalex(real_record("openalex", doi)),
        retrieved,
        normalize_crossref(real_record("crossref", doi)),
        normalize_pubmed(doi, summary) if summary is not None else None,
        IngestionScope(institution_id="I91712215", year=2025),
    )

    assert classifications(result) == {
        name: expected[name] for name in ("doi", "title", "publication_year")
    }
    assert result.status == expected["status"]
    assert result.needs_review is expected["needs_review"]
    # These records were ingested for Saarland University, 2025.
    assert "no_institution_association" not in issue_codes(result)
    assert "publication_year_out_of_scope" not in issue_codes(result)


def test_every_curated_real_record_is_tested(
    expected_reconciliation: dict[str, Any],
) -> None:
    assert sorted(expected_reconciliation) == sorted(DOIS)


def test_duplicates_are_flagged_on_every_copy(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    def result(**overrides: object) -> ReconciliationResult:
        doi = overrides.get("doi", "10.5555/abc")
        publication = make_publication(**{"raw_doi": doi, **overrides})
        crossref = make_crossref(doi=doi, raw_doi=doi)
        return reconcile_publication(publication, retrieved, crossref)

    results = [
        result(),  # W1, 10.5555/abc
        result(),  # the same work again
        result(openalex_id="W2", doi="10.5555/shared"),
        result(openalex_id="W3", doi="10.5555/shared"),  # another work, same DOI
        result(openalex_id="W4", doi="10.5555/first"),
        result(openalex_id="W4", doi="10.5555/second"),  # same work, another DOI
        result(openalex_id="W5", doi="10.5555/unique"),
    ]

    flagged = flag_duplicates(results)

    assert [issue_codes(item) for item in flagged] == [
        ["duplicate_openalex_id", "duplicate_doi"],
        ["duplicate_openalex_id", "duplicate_doi"],
        ["duplicate_doi"],
        ["duplicate_doi"],
        ["duplicate_openalex_id", "conflicting_identifiers"],
        ["duplicate_openalex_id", "conflicting_identifiers"],
        [],
    ]
    severities = {i.code: i.severity for item in flagged for i in item.issues}
    assert severities == {
        "duplicate_openalex_id": "error",
        "conflicting_identifiers": "error",
        "duplicate_doi": "warning",
    }
    assert "W2, W3" in flagged[2].issues[0].message
    # Inputs are untouched and nothing is discarded.
    assert all(item.issues == () for item in results)
    assert len(flagged) == len(results)
    assert flagged[6] is results[6]


def test_records_without_dois_are_not_duplicates_of_each_other(
    make_publication: MakePublication,
) -> None:
    results = [
        reconcile_publication(
            make_publication(
                openalex_id=work, doi=None, doi_status="missing", raw_doi=None
            ),
            lookup("not_attempted"),
        )
        for work in ("W1", "W2")
    ]

    assert [issue_codes(item) for item in flag_duplicates(results)] == [
        ["missing_doi"],
        ["missing_doi"],
    ]


def test_empty_dataset_has_no_duplicates() -> None:
    assert flag_duplicates([]) == ()


def test_result_is_deterministic_and_survives_a_json_round_trip(
    real_record: RecordLoader,
    pubmed_summaries: dict[str, dict[str, Any] | None],
    retrieved: SourceRetrieval,
) -> None:
    doi = "10.1056/nejmoa2515458"
    summary = pubmed_summaries[doi]
    assert summary is not None

    def run() -> ReconciliationResult:
        return reconcile_publication(
            normalize_openalex(real_record("openalex", doi)),
            retrieved,
            normalize_crossref(real_record("crossref", doi)),
            normalize_pubmed(doi, summary),
        )

    first, second = run(), run()

    assert first == second
    # Suitable for storage and for a frontend: plain JSON in, same object out.
    assert ReconciliationResult.model_validate_json(first.model_dump_json()) == first


def test_record_supplied_for_a_publication_without_a_doi_is_not_compared(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    retrieved: SourceRetrieval,
) -> None:
    publication = make_publication(doi=None, doi_status="missing", raw_doi=None)

    result = reconcile_publication(publication, retrieved, make_crossref())

    # Without a DOI nothing ties the Crossref record to this publication.
    assert classifications(result) == {
        "doi": "missing",
        "title": "missing",
        "publication_year": "missing",
    }
    assert result.status == "missing"
    assert issue_codes(result) == ["missing_doi"]


def test_lookup_skipped_for_a_valid_doi_is_missing_not_invalid(
    make_publication: MakePublication,
) -> None:
    result = reconcile_publication(make_publication(), lookup("not_attempted"))

    assert set(classifications(result).values()) == {"missing"}
    assert result.status == "missing"
    assert result.needs_review is False
