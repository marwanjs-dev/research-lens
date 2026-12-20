"""Aggregated report: every expected number below was worked out by hand."""

from collections.abc import Callable

import pytest

from researchlens_backend.models import (
    CrossrefMetadata,
    PartialDate,
    Publication,
    SourceRetrieval,
)
from researchlens_backend.reconciliation import (
    ClassificationCounts,
    FieldSummary,
    IssueCount,
    QualityReport,
    ReconciliationResult,
    build_quality_report,
    flag_duplicates,
    reconcile_publication,
)

MakePublication = Callable[..., Publication]
MakeCrossref = Callable[..., CrossrefMetadata]


def lookup(status: str) -> SourceRetrieval:
    return SourceRetrieval.model_validate({"source": "crossref", "status": status})


@pytest.fixture
def dataset(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> tuple[ReconciliationResult, ...]:
    """Ten records, one per row of the table in the test below."""

    def work(openalex_id: str, doi: str, **overrides: object) -> Publication:
        return make_publication(
            openalex_id=openalex_id,
            doi=doi,
            raw_doi=f"https://doi.org/{doi}",
            **overrides,
        )

    def record(doi: str, **overrides: object) -> CrossrefMetadata:
        return make_crossref(doi=doi, raw_doi=doi, **overrides)

    def retrieved(
        publication: Publication, crossref: CrossrefMetadata
    ) -> ReconciliationResult:
        return reconcile_publication(publication, lookup("retrieved"), crossref)

    y2025 = PartialDate(year=2025, month=3, day=1)
    y2026 = PartialDate(year=2026, month=1, day=9)

    results = [
        # A: identical
        retrieved(work("W1", "10.5555/a"), record("10.5555/a")),
        # B: title differs in letter case only
        retrieved(
            work("W2", "10.5555/b", title="A STUDY OF THINGS"), record("10.5555/b")
        ),
        # C: OpenAlex year 2026 is the Crossref print year; published is 2025
        retrieved(
            work("W3", "10.5555/c", publication_year=2026, publication_date=y2026),
            record("10.5555/c", published_online=y2025, published_print=y2026),
        ),
        # D: title and year both conflict
        retrieved(
            work(
                "W4",
                "10.5555/d",
                title="Something else",
                publication_year=2023,
                publication_date=None,
            ),
            record("10.5555/d"),
        ),
        # E: no DOI
        reconcile_publication(
            make_publication(
                openalex_id="W5", doi=None, doi_status="missing", raw_doi=None
            ),
            lookup("not_attempted"),
        ),
        # F: malformed DOI
        reconcile_publication(
            make_publication(
                openalex_id="W6", doi=None, doi_status="invalid", raw_doi="abc"
            ),
            lookup("not_attempted"),
        ),
        # G: Crossref has no record
        reconcile_publication(work("W7", "10.5555/g"), lookup("not_found")),
        # H: Crossref lookup failed
        reconcile_publication(work("W8", "10.5555/h"), lookup("error")),
        # I: record A again
        retrieved(work("W1", "10.5555/a"), record("10.5555/a")),
        # J: another work with B's DOI; Crossref has no title
        retrieved(work("W9", "10.5555/b"), record("10.5555/b", title=None)),
    ]
    return flag_duplicates(results)


def test_report_for_a_mixed_dataset(dataset: tuple[ReconciliationResult, ...]) -> None:
    #        status                 doi          title            year
    # A      match                  equivalent   match            match
    # B      equivalent             equivalent   equivalent       match
    # C      explained_difference   equivalent   match            explained_difference
    # D      conflict (review)      equivalent   conflict         conflict
    # E      missing                missing      missing          missing
    # F      invalid (review)       invalid      missing          missing
    # G      missing                missing      missing          missing
    # H      retrieval_error        retr. error  retr. error      retr. error
    # I      match                  equivalent   match            match
    # J      missing                equivalent   missing          match
    report = build_quality_report(dataset, records_rejected=2)

    assert report == QualityReport(
        records_processed=12,
        records_rejected=2,
        records_reconciled=10,
        unique_openalex_ids=9,
        unique_dois=6,
        duplicate_openalex_id_records=1,
        duplicate_doi_records=2,
        doi_valid=8,
        doi_missing=1,
        doi_invalid=1,
        crossref_retrieved=6,
        crossref_not_found=1,
        crossref_errors=1,
        crossref_not_attempted=2,
        status_counts=ClassificationCounts(
            match=2,
            equivalent=1,
            explained_difference=1,
            conflict=1,
            missing=3,
            invalid=1,
            retrieval_error=1,
        ),
        needs_review=2,
        records_with_errors=3,
        records_with_warnings=6,
        fields=(
            FieldSummary(
                field="doi",
                counts=ClassificationCounts(
                    equivalent=6, missing=2, invalid=1, retrieval_error=1
                ),
                compared=6,
                agreement_rate=1.0,
                unresolved_rate=0.0,
            ),
            FieldSummary(
                field="title",
                counts=ClassificationCounts(
                    match=3, equivalent=1, conflict=1, missing=4, retrieval_error=1
                ),
                compared=5,
                agreement_rate=4 / 5,
                unresolved_rate=1 / 5,
            ),
            FieldSummary(
                field="publication_year",
                counts=ClassificationCounts(
                    match=4,
                    explained_difference=1,
                    conflict=1,
                    missing=3,
                    retrieval_error=1,
                ),
                compared=6,
                agreement_rate=4 / 6,
                unresolved_rate=1 / 6,
            ),
        ),
        issues=(
            IssueCount(
                code="duplicate_openalex_id", severity="error", records=2, occurrences=2
            ),
            IssueCount(code="invalid_doi", severity="error", records=1, occurrences=1),
            IssueCount(
                code="duplicate_doi", severity="warning", records=4, occurrences=4
            ),
            IssueCount(
                code="missing_doi", severity="warning", records=1, occurrences=1
            ),
            IssueCount(
                code="unresolved_conflict", severity="warning", records=1, occurrences=2
            ),
        ),
    )


def test_record_level_groups_each_count_every_record_exactly_once(
    dataset: tuple[ReconciliationResult, ...],
) -> None:
    report = build_quality_report(dataset, records_rejected=2)
    reconciled = report.records_reconciled

    assert report.records_processed == reconciled + report.records_rejected
    assert report.status_counts.total == reconciled
    assert report.doi_valid + report.doi_missing + report.doi_invalid == reconciled
    assert (
        report.crossref_retrieved
        + report.crossref_not_found
        + report.crossref_errors
        + report.crossref_not_attempted
    ) == reconciled
    # Lookups are attempted exactly for valid DOIs.
    assert report.crossref_not_attempted == report.doi_missing + report.doi_invalid
    assert report.unique_openalex_ids + report.duplicate_openalex_id_records == (
        reconciled
    )
    assert report.unique_dois + report.duplicate_doi_records == report.doi_valid


def test_field_level_counts_and_rates_use_their_own_denominators(
    dataset: tuple[ReconciliationResult, ...],
) -> None:
    report = build_quality_report(dataset)

    for summary in report.fields:
        counts = summary.counts
        # Every reconciled record contributes one result per field.
        assert counts.total == report.records_reconciled
        assert summary.compared == (
            counts.match
            + counts.equivalent
            + counts.explained_difference
            + counts.conflict
        )
        assert summary.compared <= report.crossref_retrieved
        assert summary.agreement_rate == (
            (counts.match + counts.equivalent) / summary.compared
        )
        assert summary.unresolved_rate == counts.conflict / summary.compared
        assert summary.agreement_rate + summary.unresolved_rate <= 1


def test_a_record_with_several_issues_is_one_record(
    dataset: tuple[ReconciliationResult, ...],
) -> None:
    report = build_quality_report(dataset)
    by_code = {issue.code: issue for issue in report.issues}

    # Record D has two unresolved conflicts but is one record needing review.
    assert by_code["unresolved_conflict"].occurrences == 2
    assert by_code["unresolved_conflict"].records == 1
    assert report.status_counts.conflict == 1
    # Records A and I each carry an error and a warning.
    assert report.records_with_errors + report.records_with_warnings > len(
        [r for r in dataset if r.issues]
    )
    assert all(issue.records <= report.records_reconciled for issue in report.issues)


def test_review_and_severity_counts_are_records_not_findings(
    dataset: tuple[ReconciliationResult, ...],
) -> None:
    report = build_quality_report(dataset)

    # D needs review on two fields and F on one: two records, three findings.
    assert sum(f.needs_review for r in dataset for f in r.fields) == 3
    assert report.needs_review == 2
    # Three records carry errors (A, I, F); six carry warnings.
    assert report.records_with_errors == 3
    assert report.records_with_warnings == 6
    assert sum(i.occurrences for i in report.issues if i.severity == "warning") == 7


def test_empty_dataset() -> None:
    report = build_quality_report([])

    assert report == QualityReport(
        records_processed=0,
        records_rejected=0,
        records_reconciled=0,
        unique_openalex_ids=0,
        unique_dois=0,
        duplicate_openalex_id_records=0,
        duplicate_doi_records=0,
        doi_valid=0,
        doi_missing=0,
        doi_invalid=0,
        crossref_retrieved=0,
        crossref_not_found=0,
        crossref_errors=0,
        crossref_not_attempted=0,
        status_counts=ClassificationCounts(),
        needs_review=0,
        records_with_errors=0,
        records_with_warnings=0,
        fields=tuple(
            FieldSummary(
                field=name,
                counts=ClassificationCounts(),
                compared=0,
                agreement_rate=None,
                unresolved_rate=None,
            )
            for name in ("doi", "title", "publication_year")
        ),
        issues=(),
    )


def test_only_rejected_records() -> None:
    report = build_quality_report([], records_rejected=3)

    assert report.records_processed == 3
    assert report.records_reconciled == 0
    assert report.status_counts.total == 0


def test_rates_are_none_when_nothing_was_compared(
    make_publication: MakePublication,
) -> None:
    results = [reconcile_publication(make_publication(), lookup("not_found"))]

    report = build_quality_report(results)

    assert [summary.compared for summary in report.fields] == [0, 0, 0]
    assert [summary.agreement_rate for summary in report.fields] == [None, None, None]


def test_report_is_deterministic_and_serializable(
    dataset: tuple[ReconciliationResult, ...],
) -> None:
    first = build_quality_report(dataset, records_rejected=2)
    second = build_quality_report(tuple(reversed(dataset)), records_rejected=2)

    # Record order does not affect any statistic.
    assert first == second
    assert QualityReport.model_validate_json(first.model_dump_json()) == first
