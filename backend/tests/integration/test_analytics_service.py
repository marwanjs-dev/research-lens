"""Analytics against a real MongoDB, checked against hand-calculated values."""

import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pymongo.database import Database

from researchlens_backend.db.mongodb import Document
from researchlens_backend.models import Author, Institution, Topic
from researchlens_backend.repositories import (
    PublicationFilter,
    PublicationRecord,
    PublicationRepository,
)
from researchlens_backend.services.analytics import (
    AnalyticsFilter,
    AnalyticsService,
    CitationStatistics,
)

pytestmark = pytest.mark.mongodb

MakeRecord = Callable[..., PublicationRecord]
SAARLAND = "I91712215"
PARTNER = "I3000000002"
NO_DOI: dict[str, Any] = {"doi": None, "doi_status": "missing", "raw_doi": None}
FIXTURES = Path(__file__).parents[1] / "fixtures"


def without_filters(model: Any) -> dict[str, Any]:  # noqa: ANN401
    dumped: dict[str, Any] = model.model_dump(exclude={"filters"})
    return dumped


def strip(expected: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in expected.items() if key != "why"}


# --- golden dataset -------------------------------------------------------------


def test_golden_overview(
    golden_database: Database[Document], expected_analytics: dict[str, Any]
) -> None:
    analytics = AnalyticsService(golden_database)

    assert without_filters(analytics.overview()) == expected_analytics["all"]
    # Every golden record was ingested for Saarland, so that filter changes nothing.
    assert (
        without_filters(analytics.overview(AnalyticsFilter(institution_id=SAARLAND)))
        == expected_analytics["all"]
    )
    assert without_filters(
        analytics.overview(AnalyticsFilter(institution_id=PARTNER))
    ) == strip(expected_analytics["partner"])
    assert without_filters(
        analytics.overview(AnalyticsFilter(exclude_identity_conflicts=True))
    ) == strip(expected_analytics["without_identity_conflicts"])


def test_institution_totals_must_not_be_added_up(
    golden_database: Database[Document],
) -> None:
    analytics = AnalyticsService(golden_database)

    everything = analytics.overview().work_records
    per_institution = [
        analytics.overview(AnalyticsFilter(institution_id=item)).work_records
        for item in (SAARLAND, PARTNER)
    ]

    assert per_institution == [20, 3]
    assert everything == 20  # not 23: three records belong to both


def test_golden_trends(
    golden_database: Database[Document], expected_analytics: dict[str, Any]
) -> None:
    analytics = AnalyticsService(golden_database)

    trends = analytics.trends()

    assert [year.model_dump() for year in trends.years] == expected_analytics["trends"]
    assert (trends.work_records, trends.year_unknown) == (20, 0)
    assert sum(year.work_records for year in trends.years) == 20
    only_2024 = analytics.trends(AnalyticsFilter(from_year=2024, to_year=2024))
    assert [year.model_dump() for year in only_2024.years] == (
        expected_analytics["trends"][:1]
    )
    partner = analytics.trends(AnalyticsFilter(institution_id=PARTNER))
    assert [(year.year, year.work_records) for year in partner.years] == [(2024, 3)]


def test_golden_topics(
    golden_database: Database[Document], expected_analytics: dict[str, Any]
) -> None:
    expected = expected_analytics["topics"]
    analytics = AnalyticsService(golden_database)

    top = analytics.topics(limit=2)
    everything = analytics.topics(limit=100)

    assert [topic.model_dump() for topic in top.topics] == expected["top"]
    assert top.distinct_topics == expected["distinct_topics"]
    assert top.records_without_topics == expected["records_without_topics"]
    assert top.work_records == 20
    counts = [topic.work_records for topic in everything.topics]
    assert len(counts) == expected["distinct_topics"]
    assert sum(counts) == expected["sum_of_topic_counts"]  # more than 20 records
    assert counts == sorted(counts, reverse=True)
    conflict = analytics.topics(AnalyticsFilter(status="conflict"))
    assert sorted(topic.openalex_id for topic in conflict.topics) == [
        "T10025",
        "T10682",
        "T11804",
    ]


def raw_collaborators(golden: ModuleType) -> dict[str, int]:
    """Shared-record counts read straight from the raw API payloads.

    An independent calculation: plain Python over the saved JSON, sharing no
    code with the normalisation, the storage or the aggregation pipeline.
    """
    counts: dict[str, int] = {}
    for record in golden.load_dataset():
        others = {
            institution["id"].rsplit("/", 1)[-1]
            for authorship in record.openalex["authorships"]
            for institution in authorship["institutions"]
        } - {SAARLAND}
        for openalex_id in others:
            counts[openalex_id] = counts.get(openalex_id, 0) + 1
    return counts


def test_golden_collaboration(
    golden: ModuleType,
    golden_database: Database[Document],
    expected_analytics: dict[str, Any],
) -> None:
    expected = expected_analytics["collaboration"]
    analytics = AnalyticsService(golden_database)

    result = analytics.collaboration(
        AnalyticsFilter(institution_id=SAARLAND), limit=100
    )

    first = result.collaborators[0]
    assert {
        "openalex_id": first.openalex_id,
        "name": first.name,
        "shared_work_records": first.shared_work_records,
    } == expected["top"]
    assert result.work_records == 20
    assert result.records_with_collaborators == expected["records_with_collaborators"]
    found = {
        item.openalex_id: item.shared_work_records for item in result.collaborators
    }
    assert SAARLAND not in found
    independent = raw_collaborators(golden)
    assert result.distinct_collaborators == len(independent)
    top_100 = dict(
        sorted(independent.items(), key=lambda item: (-item[1], item[0]))[:100]
    )
    assert found == top_100

    partner = analytics.collaboration(AnalyticsFilter(institution_id=PARTNER))
    assert [
        (item.openalex_id, item.shared_work_records) for item in partner.collaborators
    ] == [(SAARLAND, 3)]


def test_golden_quality(
    golden_database: Database[Document], expected_analytics: dict[str, Any]
) -> None:
    expected = expected_analytics["quality"]

    quality = AnalyticsService(golden_database).quality()

    assert quality.work_records == 20
    assert (quality.reconciled, quality.not_reconciled) == (20, 0)
    assert quality.status_counts.model_dump() == expected["status_counts"]
    assert quality.status_counts.total == quality.reconciled
    assert quality.needs_review == expected["needs_review"]
    assert quality.crossref.model_dump() == expected["crossref"]
    assert {item.field: item.missing for item in quality.missing_metadata} == expected[
        "missing_metadata"
    ]
    assert {item.field: item.rate for item in quality.missing_metadata}[
        "citation_count"
    ] == 0.05
    assert quality.identity_conflicts.model_dump() == expected["identity_conflicts"]
    assert {item.code: item.records for item in quality.issues} == expected["issues"]
    assert [item.field for item in quality.fields] == [
        "doi",
        "title",
        "publication_year",
    ]
    for field in quality.fields:
        wanted = strip(expected["fields"][field.field])
        actual = {
            **field.counts.model_dump(),
            "compared": field.compared,
            "agreement_rate": field.agreement_rate,
            "unresolved_rate": field.unresolved_rate,
        }
        assert {name: actual[name] for name in wanted} == wanted
        assert field.counts.total == 20
        # An explained difference is neither agreement nor an unresolved conflict.
        assert field.compared == (
            field.counts.match
            + field.counts.equivalent
            + field.counts.explained_difference
            + field.counts.conflict
        )


@pytest.mark.parametrize(
    "filters",
    [
        AnalyticsFilter(),
        AnalyticsFilter(institution_id=SAARLAND),
        AnalyticsFilter(institution_id=PARTNER),
        AnalyticsFilter(institution_id="I404"),
        AnalyticsFilter(from_year=2025),
        AnalyticsFilter(to_year=2024),
        AnalyticsFilter(from_year=2024, to_year=2025, status="match"),
        AnalyticsFilter(status="explained_difference"),
        AnalyticsFilter(status="conflict", institution_id=PARTNER),
        AnalyticsFilter(exclude_identity_conflicts=True),
        AnalyticsFilter(institution_id=SAARLAND, exclude_identity_conflicts=True),
    ],
)
def test_every_statistic_uses_the_same_selection(
    golden_database: Database[Document], filters: AnalyticsFilter
) -> None:
    analytics = AnalyticsService(golden_database)
    stored = PublicationRepository(golden_database).count(
        PublicationFilter(
            institution_id=filters.institution_id,
            from_year=filters.from_year,
            to_year=filters.to_year,
            status=filters.status,
            has_identity_conflict=False if filters.exclude_identity_conflicts else None,
        )
    )

    sizes = [
        analytics.overview(filters).work_records,
        analytics.trends(filters).work_records,
        analytics.topics(filters).work_records,
        analytics.quality(filters).work_records,
    ]
    if filters.institution_id is not None:
        sizes.append(analytics.collaboration(filters).work_records)

    assert sizes == [stored] * len(sizes)
    quality = analytics.quality(filters)
    overview = analytics.overview(filters)
    assert quality.status_counts.total + quality.not_reconciled == stored
    assert overview.with_doi + overview.without_doi == stored
    assert overview.citations.known + overview.citations.unknown == stored
    assert sum(quality.crossref.model_dump().values()) == quality.reconciled


def test_golden_expectations_file_is_internally_consistent() -> None:
    expected = json.loads(
        (FIXTURES / "golden_analytics_expected.json").read_text(encoding="utf-8")
    )

    counts = [0, 0, 0, 0, *range(5, 12), 13, 14, 15, 102, 107, 112, 115, 164]
    assert expected["all"]["citations"]["total"] == sum(counts) == 698
    assert expected["all"]["citations"]["mean"] == 698 / 19
    assert sum(expected["quality"]["status_counts"].values()) == 20


# --- hand-made edge cases -----------------------------------------------------------


def store(
    database: Database[Document],
    make_record: MakeRecord,
    *records: dict[str, Any],
    institution_id: str = SAARLAND,
) -> AnalyticsService:
    publications = PublicationRepository(database)
    for number, fields in enumerate(records, start=1):
        fields = {
            "openalex_id": f"W{number}",
            "doi": f"10.5555/w{number}",
            "raw_doi": f"10.5555/w{number}",
            **fields,
        }
        owner = fields.pop("institution", institution_id)
        publications.upsert(make_record(**fields), institution_id=owner)
    return AnalyticsService(database)


def test_no_publications(database: Database[Document]) -> None:
    analytics = AnalyticsService(database)

    overview = analytics.overview()
    quality = analytics.quality()

    assert overview.work_records == 0
    assert overview.citations == CitationStatistics(
        known=0, unknown=0, total=None, mean=None, median=None
    )
    assert (overview.publication_years, overview.first_year, overview.last_year) == (
        0,
        None,
        None,
    )
    assert analytics.trends().years == ()
    assert analytics.topics().topics == ()
    collaboration = analytics.collaboration(AnalyticsFilter(institution_id=SAARLAND))
    assert collaboration.collaborators == ()
    assert collaboration.records_with_collaborators == 0
    assert (quality.work_records, quality.reconciled, quality.needs_review) == (0, 0, 0)
    assert quality.status_counts.total == 0
    assert all(item.rate is None for item in quality.missing_metadata)
    assert all(field.agreement_rate is None for field in quality.fields)
    assert quality.issues == ()


def test_unknown_citations_are_left_out_of_every_denominator(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(
        database,
        make_record,
        {"citation_count": 7},
        {"citation_count": 7},  # the same count twice is two values
        {"citation_count": 0},  # a known zero
        {"citation_count": None},  # unknown
    )

    citations = analytics.overview().citations

    # (7 + 7 + 0) / 3, not / 4; the median of 0, 7, 7 is 7.
    assert citations == CitationStatistics(
        known=3, unknown=1, total=14, mean=14 / 3, median=7.0
    )


def test_only_unknown_citations_give_null_not_zero(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(
        database, make_record, {"citation_count": None}, {"citation_count": None}
    )

    overview = analytics.overview()
    (year,) = analytics.trends().years

    unavailable = CitationStatistics(
        known=0, unknown=2, total=None, mean=None, median=None
    )
    assert overview.citations == unavailable
    assert year.citations == unavailable
    assert overview.work_records == 2


def test_only_zero_citations_give_zero_not_null(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(database, make_record, {"citation_count": 0})

    assert analytics.overview().citations == CitationStatistics(
        known=1, unknown=0, total=0, mean=0.0, median=0.0
    )


def test_even_number_of_counts_has_a_midpoint_median(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(
        database,
        make_record,
        *({"citation_count": count} for count in (1, 2, 10, 100)),
    )

    assert analytics.overview().citations.median == 6.0


def test_records_without_a_year_are_counted_apart(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(
        database,
        make_record,
        {"publication_year": 2023, "citation_count": 4},
        {"publication_year": 2025, "citation_count": 6},
        {"publication_year": None, "publication_date": None, "citation_count": 50},
    )

    overview = analytics.overview()
    trends = analytics.trends()

    assert (overview.publication_years, overview.year_unknown) == (2, 1)
    assert (overview.first_year, overview.last_year) == (2023, 2025)
    assert overview.citations.total == 60  # the record still counts overall
    assert [(year.year, year.citations.total) for year in trends.years] == [
        (2023, 4),
        (2025, 6),
    ]
    assert (trends.work_records, trends.year_unknown) == (3, 1)
    ranged = analytics.overview(AnalyticsFilter(from_year=2024))
    assert ranged.work_records == 1  # a record without a year is in no year range


def topic(number: int) -> Topic:
    return Topic(openalex_id=f"T{number}", name=f"Topic {number}")


def test_a_record_counts_once_per_topic(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(
        database,
        make_record,
        {"topics": (topic(1), topic(2), topic(3))},
        {"topics": (topic(2), topic(2))},  # listed twice: still one record
        {"topics": (topic(2), topic(3))},
        {"topics": ()},
    )

    topics = analytics.topics()

    assert [
        (item.openalex_id, item.work_records, item.share) for item in topics.topics
    ] == [
        ("T2", 3, 0.75),
        ("T3", 2, 0.5),
        ("T1", 1, 0.25),
    ]
    assert (topics.work_records, topics.records_without_topics) == (4, 1)
    assert topics.distinct_topics == 3
    assert [item.openalex_id for item in analytics.topics(limit=1).topics] == ["T2"]
    assert analytics.topics(limit=1).distinct_topics == 3


def author(number: int, *institutions: str) -> Author:
    return Author(
        openalex_id=f"A{number}",
        name=f"Author {number}",
        institutions=tuple(
            Institution(openalex_id=item, name=f"Name of {item}", country_code="DE")
            for item in institutions
        ),
    )


def test_collaborators_are_counted_per_shared_record(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(
        database,
        make_record,
        # Two authors from IY on one paper: one shared record with IY.
        {"authors": (author(1, SAARLAND, "IY"), author(2, "IY"), author(3, "IZ"))},
        {"authors": (author(1, SAARLAND),)},  # no collaborator
        {"authors": (author(1, SAARLAND, "IZ"), author(4, SAARLAND, "IZ"))},
        {"authors": (author(5, "IZ"),), "institution": "IZ"},  # not Saarland's
    )

    result = analytics.collaboration(AnalyticsFilter(institution_id=SAARLAND))

    assert [
        (item.openalex_id, item.name, item.country_code, item.shared_work_records)
        for item in result.collaborators
    ] == [("IZ", "Name of IZ", "DE", 2), ("IY", "Name of IY", "DE", 1)]
    assert (result.work_records, result.records_with_collaborators) == (3, 2)
    assert result.distinct_collaborators == 2
    limited = analytics.collaboration(AnalyticsFilter(institution_id=SAARLAND), limit=1)
    assert [item.openalex_id for item in limited.collaborators] == ["IZ"]
    assert limited.distinct_collaborators == 2


def test_collaboration_needs_an_institution(database: Database[Document]) -> None:
    with pytest.raises(ValueError, match="institution_id"):
        AnalyticsService(database).collaboration(AnalyticsFilter())


@pytest.mark.parametrize("limit", [0, 101, -1])
def test_ranking_limits_are_bounded(database: Database[Document], limit: int) -> None:
    analytics = AnalyticsService(database)

    with pytest.raises(ValueError, match="limit must be between"):
        analytics.topics(limit=limit)
    with pytest.raises(ValueError, match="limit must be between"):
        analytics.collaboration(AnalyticsFilter(institution_id=SAARLAND), limit=limit)


def test_unreconciled_and_unverifiable_records_are_not_agreement(
    database: Database[Document], make_record: MakeRecord
) -> None:
    analytics = store(database, make_record, {}, NO_DOI)
    plain = make_record(openalex_id="W9", doi="10.5555/w9", raw_doi="10.5555/w9")
    PublicationRepository(database).upsert(
        PublicationRecord(publication=plain.publication), institution_id=SAARLAND
    )

    quality = analytics.quality()

    assert (quality.work_records, quality.reconciled, quality.not_reconciled) == (
        3,
        2,
        1,
    )
    assert quality.status_counts.match == 1
    assert quality.status_counts.missing == 1
    assert quality.crossref.model_dump() == {
        "retrieved": 1,
        "not_found": 0,
        "error": 0,
        "not_attempted": 1,
    }
    title = next(field for field in quality.fields if field.field == "title")
    # One record was compared; the one without a DOI is "missing", not a
    # disagreement, and does not dilute the agreement rate.
    assert (title.compared, title.agreement_rate, title.counts.missing) == (1, 1.0, 1)
    assert {item.code: item.records for item in quality.issues} == {"missing_doi": 1}


def test_current_and_historical_identity_conflicts_are_distinguished(
    database: Database[Document], make_record: MakeRecord
) -> None:
    publications = PublicationRepository(database)
    shared = {"doi": "10.5555/shared", "raw_doi": "10.5555/shared"}
    publications.upsert(
        make_record(openalex_id="W1", **shared), institution_id=SAARLAND
    )
    publications.upsert(make_record(openalex_id="W2", **shared), institution_id="IZ")
    # W3 changed its DOI once: flagged, but it shares its DOI with nobody.
    publications.upsert(
        make_record(openalex_id="W3", doi="10.5555/old", raw_doi="10.5555/old"),
        institution_id=SAARLAND,
    )
    publications.upsert(
        make_record(openalex_id="W3", doi="10.5555/new", raw_doi="10.5555/new"),
        institution_id=SAARLAND,
    )
    analytics = AnalyticsService(database)

    everything = analytics.quality().identity_conflicts
    saarland = analytics.quality(AnalyticsFilter(institution_id=SAARLAND))

    assert (everything.records_flagged, everything.records_sharing_doi_now) == (3, 2)
    # W1's twin belongs to another institution; it is still a twin.
    assert saarland.identity_conflicts.records_flagged == 2
    assert saarland.identity_conflicts.records_sharing_doi_now == 1
    assert analytics.overview().records_with_identity_conflicts == 3
    assert (
        analytics.overview(
            AnalyticsFilter(exclude_identity_conflicts=True)
        ).work_records
        == 0
    )
