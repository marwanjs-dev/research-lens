"""PublicationRepository against a real MongoDB.

These tests need a real server on purpose: uniqueness, atomic upserts,
``$addToSet`` and index behaviour are enforced by MongoDB itself, and a mock
would simply return whatever the test told it to.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError, OperationFailure

from researchlens_backend.db.mongodb import Document
from researchlens_backend.models import PartialDate, Publication
from researchlens_backend.normalization import normalize_openalex
from researchlens_backend.repositories import (
    IdentityConflict,
    PublicationFilter,
    PublicationRecord,
    PublicationRepository,
    SourceRecord,
)
from researchlens_backend.repositories import publications as publications_module

pytestmark = pytest.mark.mongodb

MakeRecord = Callable[..., PublicationRecord]
NO_DOI: dict[str, Any] = {"doi": None, "doi_status": "missing", "raw_doi": None}
SAARLAND = "I91712215"
HEIDELBERG = "I223822909"
START = datetime(2026, 1, 1, tzinfo=UTC)


def stored_ids(
    repository: PublicationRepository,
    filters: PublicationFilter | None = None,
    **page: int,
) -> list[str]:
    return [
        item.publication.openalex_id
        for item in repository.list_publications(filters, **page)
    ]


# --- basic operations --------------------------------------------------------


def test_insert_and_retrieve(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    record = make_record()

    outcome = publications.upsert(record, institution_id=SAARLAND, run_id="run-1")

    assert (outcome.openalex_id, outcome.action, outcome.conflicts) == (
        "W1",
        "inserted",
        (),
    )
    stored = publications.get("W1")
    assert stored is not None
    assert stored.publication == record.publication
    assert stored.institution_ids == (SAARLAND,)
    assert stored.reconciliation_status == "match"
    assert stored.needs_review is False
    assert stored.identity_conflicts == ()
    assert stored.created_at == stored.updated_at == stored.last_seen_at == START
    assert (stored.first_run_id, stored.last_run_id) == ("run-1", "run-1")


def test_unknown_publication(publications: PublicationRepository) -> None:
    assert publications.get("W404") is None
    assert publications.get_evidence("W404") is None
    assert publications.find_by_doi("10.5555/unknown") == ()
    assert publications.list_publications() == ()
    assert publications.count() == 0


def test_evidence_is_returned_exactly_as_stored(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    record = make_record()
    publications.upsert(record, institution_id=SAARLAND, run_id="run-1")

    evidence = publications.get_evidence("W1")

    assert evidence is not None
    assert evidence.reconciliation == record.reconciliation
    assert evidence.sources == record.sources
    assert evidence.original_sources == record.sources
    assert evidence.external_evidence == ()
    assert [version.citation_count for version in evidence.history] == [4]
    assert evidence.history[0].recorded_at == START
    assert evidence.history[0].run_id == "run-1"
    assert evidence.history[0].reconciliation_status == "match"


def test_publication_without_reconciliation(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    record = PublicationRecord(publication=make_record().publication)

    publications.upsert(record, institution_id=SAARLAND)

    stored = publications.get("W1")
    evidence = publications.get_evidence("W1")
    assert stored is not None and evidence is not None
    assert stored.reconciliation_status is None
    assert stored.needs_review is False
    assert (stored.first_run_id, stored.last_run_id) == (None, None)
    assert evidence.reconciliation is None
    assert evidence.sources == ()
    assert publications.count(PublicationFilter(status="match")) == 0


def test_storage_details_are_not_exposed(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    publications.upsert(make_record(), institution_id=SAARLAND)

    stored = publications.get("W1")
    evidence = publications.get_evidence("W1")

    assert stored is not None and evidence is not None
    exposed = stored.model_dump_json() + evidence.model_dump_json()
    assert '"_id"' not in exposed
    assert "content_hash" not in stored.model_dump()


# --- filtering, pagination and counting ---------------------------------------


@pytest.fixture
def library(
    publications: PublicationRepository, make_record: MakeRecord
) -> PublicationRepository:
    """Five publications: W1-W3 Saarland (W3 also Heidelberg), W4-W5 Heidelberg.

    W1 and W4 are from 2024, the rest from 2025. W2 has no DOI (status
    "missing"); the others match.
    """
    plan = [
        ("W1", 2024, SAARLAND, {}),
        ("W2", 2025, SAARLAND, NO_DOI),
        ("W3", 2025, SAARLAND, {}),
        ("W4", 2024, HEIDELBERG, {}),
        ("W5", 2025, HEIDELBERG, {}),
    ]
    for openalex_id, year, institution_id, extra in plan:
        fields = {"doi": f"10.5555/{openalex_id.lower()}", **extra}
        if fields["doi"] is not None:
            fields["raw_doi"] = fields["doi"]
        publications.upsert(
            make_record(openalex_id=openalex_id, publication_year=year, **fields),
            institution_id=institution_id,
        )
    publications.upsert(
        make_record(
            openalex_id="W3",
            publication_year=2025,
            doi="10.5555/w3",
            raw_doi="10.5555/w3",
        ),
        institution_id=HEIDELBERG,
    )
    return publications


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (None, ["W1", "W2", "W3", "W4", "W5"]),
        (PublicationFilter(), ["W1", "W2", "W3", "W4", "W5"]),
        (PublicationFilter(institution_id=SAARLAND), ["W1", "W2", "W3"]),
        (PublicationFilter(institution_id=HEIDELBERG), ["W3", "W4", "W5"]),
        (PublicationFilter(year=2024), ["W1", "W4"]),
        (PublicationFilter(institution_id=SAARLAND, year=2025), ["W2", "W3"]),
        (PublicationFilter(status="missing"), ["W2"]),
        (PublicationFilter(status="match"), ["W1", "W3", "W4", "W5"]),
        (
            PublicationFilter(institution_id=HEIDELBERG, year=2025, status="match"),
            ["W3", "W5"],
        ),
        (PublicationFilter(institution_id="I404"), []),
        (PublicationFilter(year=1999), []),
        (PublicationFilter(status="conflict"), []),
        (PublicationFilter(institution_id=HEIDELBERG, status="missing"), []),
    ],
)
def test_filters_and_counts_agree(
    library: PublicationRepository,
    filters: PublicationFilter | None,
    expected: list[str],
) -> None:
    assert stored_ids(library, filters) == expected
    assert library.count(filters) == len(expected)


def test_pagination_covers_everything_once(library: PublicationRepository) -> None:
    pages = [stored_ids(library, limit=2, offset=offset) for offset in (0, 2, 4, 6)]

    assert pages == [["W1", "W2"], ["W3", "W4"], ["W5"], []]


def test_pagination_respects_filters(library: PublicationRepository) -> None:
    saarland = PublicationFilter(institution_id=SAARLAND)

    assert stored_ids(library, saarland, limit=2) == ["W1", "W2"]
    assert stored_ids(library, saarland, limit=2, offset=2) == ["W3"]
    assert library.count(saarland) == 3


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (201, 0), (-5, 0), (10, -1)])
def test_invalid_page_is_rejected(
    publications: PublicationRepository, limit: int, offset: int
) -> None:
    with pytest.raises(ValueError, match="must"):
        publications.list_publications(limit=limit, offset=offset)


# --- identity and deduplication ----------------------------------------------


def test_repeated_insertion_keeps_one_publication(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    record = make_record()
    publications.upsert(record, institution_id=SAARLAND, run_id="run-1")
    before = publications.get("W1")

    outcomes = [
        publications.upsert(record, institution_id=SAARLAND, run_id="run-2")
        for _ in range(3)
    ]

    assert [outcome.action for outcome in outcomes] == ["unchanged"] * 3
    assert publications.count() == 1
    after = publications.get("W1")
    evidence = publications.get_evidence("W1")
    assert before is not None and after is not None and evidence is not None
    assert after.publication == before.publication
    assert after.created_at == before.created_at
    assert after.updated_at == before.updated_at
    assert after.last_seen_at > before.last_seen_at
    assert (after.first_run_id, after.last_run_id) == ("run-1", "run-2")
    assert len(evidence.history) == 1


@pytest.mark.parametrize(
    "notation",
    [
        "10.5555/abc",
        "10.5555/ABC",
        "https://doi.org/10.5555/abc",
        "HTTPS://DOI.ORG/10.5555/Abc",
        "doi:10.5555/abc",
        "  http://dx.doi.org/10.5555/abc  ",
    ],
)
def test_equivalent_doi_notations_are_one_identity(
    publications: PublicationRepository, notation: str
) -> None:
    def raw(doi: str) -> dict[str, Any]:
        return {"id": "https://openalex.org/W77", "doi": doi, "display_name": "T"}

    first = normalize_openalex(raw("https://doi.org/10.5555/abc"))
    again = normalize_openalex(raw(notation))
    publications.upsert(PublicationRecord(publication=first), institution_id=SAARLAND)
    publications.upsert(PublicationRecord(publication=again), institution_id=SAARLAND)

    assert publications.count() == 1
    found = publications.find_by_doi(notation)
    assert [item.publication.openalex_id for item in found] == ["W77"]
    assert found[0].publication.doi == "10.5555/abc"
    assert found[0].identity_conflicts == ()


def test_text_that_is_not_a_doi_finds_nothing(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    publications.upsert(make_record(), institution_id=SAARLAND)

    assert publications.find_by_doi("not a doi") == ()
    assert publications.find_by_doi("") == ()


def test_many_publications_may_lack_a_doi(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    for number in range(1, 6):
        outcome = publications.upsert(
            make_record(openalex_id=f"W{number}", **NO_DOI), institution_id=SAARLAND
        )
        assert (outcome.action, outcome.conflicts) == ("inserted", ())

    assert publications.count() == 5
    for item in publications.list_publications():
        assert item.publication.doi is None
        assert item.publication.doi_status == "missing"
        assert item.identity_conflicts == ()


def test_two_work_ids_with_one_doi_are_stored_separately_and_flagged(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    first = publications.upsert(make_record(openalex_id="W1"), institution_id=SAARLAND)
    second = publications.upsert(
        make_record(openalex_id="W2", title="Another record of the same work"),
        institution_id=SAARLAND,
    )

    w1_conflict = IdentityConflict(
        kind="shared_doi", openalex_id="W1", doi="10.5555/abc", other_openalex_id="W2"
    )
    w2_conflict = IdentityConflict(
        kind="shared_doi", openalex_id="W2", doi="10.5555/abc", other_openalex_id="W1"
    )
    assert first.conflicts == ()
    assert second.conflicts == (w2_conflict,)
    assert publications.count() == 2
    found = publications.find_by_doi("10.5555/abc")
    assert [item.publication.openalex_id for item in found] == ["W1", "W2"]
    assert [item.publication.title for item in found] == [
        "A study of things",
        "Another record of the same work",
    ]
    assert [item.identity_conflicts for item in found] == [
        (w1_conflict,),
        (w2_conflict,),
    ]
    assert publications.identity_conflicts(["W1", "W2", "W404"]) == (
        w1_conflict,
        w2_conflict,
    )
    assert publications.identity_conflicts(["W404"]) == ()


def test_identity_conflicts_are_not_recorded_twice(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    for citations in (1, 2, 3):
        publications.upsert(
            make_record(openalex_id="W1", citation_count=citations),
            institution_id=SAARLAND,
        )
        publications.upsert(
            make_record(openalex_id="W2", citation_count=citations),
            institution_id=SAARLAND,
        )

    assert len(publications.identity_conflicts(["W1"])) == 1
    assert len(publications.identity_conflicts(["W2"])) == 1


def test_changed_doi_on_a_known_work_is_recorded(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    publications.upsert(make_record(), institution_id=SAARLAND)

    outcome = publications.upsert(
        make_record(doi="10.5555/other", raw_doi="10.5555/other"),
        institution_id=SAARLAND,
    )

    conflict = IdentityConflict(
        kind="doi_changed",
        openalex_id="W1",
        doi="10.5555/other",
        previous_doi="10.5555/abc",
    )
    assert outcome.action == "updated"
    assert outcome.conflicts == (conflict,)
    stored = publications.get("W1")
    evidence = publications.get_evidence("W1")
    assert stored is not None and evidence is not None
    assert stored.publication.doi == "10.5555/other"
    assert stored.identity_conflicts == (conflict,)
    assert [version.doi for version in evidence.history] == [
        "10.5555/abc",
        "10.5555/other",
    ]
    assert publications.count() == 1


def test_gaining_a_doi_is_an_update_not_a_conflict(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    publications.upsert(make_record(**NO_DOI), institution_id=SAARLAND)

    outcome = publications.upsert(make_record(), institution_id=SAARLAND)

    assert (outcome.action, outcome.conflicts) == ("updated", ())


def test_the_database_itself_rejects_a_second_document_for_one_work(
    publications: PublicationRepository,
    database: Database[Document],
    make_record: MakeRecord,
) -> None:
    publications.upsert(make_record(), institution_id=SAARLAND)

    with pytest.raises(DuplicateKeyError):
        database["publications"].insert_one({"_id": "W1"})


# --- institutions --------------------------------------------------------------


def test_publication_shared_by_two_institutions_is_stored_once(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    record = make_record()

    first = publications.upsert(record, institution_id=SAARLAND)
    second = publications.upsert(record, institution_id=HEIDELBERG)
    third = publications.upsert(record, institution_id=HEIDELBERG)

    assert [first.action, second.action, third.action] == [
        "inserted",
        "updated",
        "unchanged",
    ]
    assert publications.count() == 1
    stored = publications.get("W1")
    assert stored is not None
    assert stored.institution_ids == (SAARLAND, HEIDELBERG)
    for institution_id in (SAARLAND, HEIDELBERG):
        assert stored_ids(
            publications, PublicationFilter(institution_id=institution_id)
        ) == ["W1"]


def test_update_for_one_institution_keeps_the_other_association(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    publications.upsert(make_record(citation_count=4), institution_id=SAARLAND)
    publications.upsert(make_record(citation_count=4), institution_id=HEIDELBERG)

    for citations in (5, 6):
        publications.upsert(
            make_record(citation_count=citations), institution_id=HEIDELBERG
        )

    stored = publications.get("W1")
    assert stored is not None
    assert stored.publication.citation_count == 6
    assert stored.institution_ids == (SAARLAND, HEIDELBERG)
    assert publications.count(PublicationFilter(institution_id=SAARLAND)) == 1


def test_associations_survive_alternating_updates_from_three_institutions(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    institutions = [SAARLAND, HEIDELBERG, "I3"]
    for citations in range(9):
        publications.upsert(
            make_record(citation_count=citations),
            institution_id=institutions[citations % 3],
        )

    stored = publications.get("W1")
    assert stored is not None
    assert stored.institution_ids == (SAARLAND, HEIDELBERG, "I3")
    assert stored.publication.citation_count == 8
    assert publications.count() == 1


# --- updates and provenance -----------------------------------------------------


def test_updated_citation_count_keeps_the_original_evidence(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    original = make_record(citation_count=4)
    publications.upsert(original, institution_id=SAARLAND, run_id="run-1")

    updated = make_record(citation_count=9)
    outcome = publications.upsert(updated, institution_id=SAARLAND, run_id="run-2")

    assert outcome.action == "updated"
    assert publications.count() == 1
    stored = publications.get("W1")
    evidence = publications.get_evidence("W1")
    assert stored is not None and evidence is not None
    assert stored.publication == updated.publication
    assert stored.created_at == START
    assert stored.updated_at == START + timedelta(minutes=1)
    assert (stored.first_run_id, stored.last_run_id) == ("run-1", "run-2")
    # Latest evidence describes the current state ...
    assert evidence.sources == updated.sources
    assert evidence.reconciliation == updated.reconciliation
    # ... and what was first received is still there, unmodified.
    assert evidence.original_sources == original.sources
    payload = evidence.original_sources[0].payload()
    assert isinstance(payload, dict) and payload["cited_by_count"] == 4
    assert [
        (version.run_id, version.citation_count) for version in evidence.history
    ] == [("run-1", 4), ("run-2", 9)]
    assert evidence.history[0].content_hash != evidence.history[1].content_hash


def test_changed_source_payload_alone_is_an_update(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    publications.upsert(make_record(payload={"id": "W1", "v": 1}), institution_id="I1")

    outcome = publications.upsert(
        make_record(payload={"id": "W1", "v": 2}), institution_id="I1"
    )

    evidence = publications.get_evidence("W1")
    assert outcome.action == "updated"
    assert evidence is not None
    assert evidence.sources[0].payload() == {"id": "W1", "v": 2}
    assert evidence.original_sources[0].payload() == {"id": "W1", "v": 1}


def test_history_is_bounded_but_the_original_evidence_is_kept(
    publications: PublicationRepository,
    make_record: MakeRecord,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(publications_module, "HISTORY_LIMIT", 3)
    for citations in range(1, 7):
        publications.upsert(
            make_record(citation_count=citations), institution_id=SAARLAND
        )

    evidence = publications.get_evidence("W1")

    assert evidence is not None
    assert [version.citation_count for version in evidence.history] == [4, 5, 6]
    payload = evidence.original_sources[0].payload()
    assert isinstance(payload, dict) and payload["cited_by_count"] == 1


@pytest.mark.parametrize("citations", [None, 0, 7])
def test_unknown_and_zero_citation_counts_stay_distinct(
    publications: PublicationRepository,
    database: Database[Document],
    make_record: MakeRecord,
    citations: int | None,
) -> None:
    publications.upsert(make_record(citation_count=citations), institution_id=SAARLAND)

    stored = publications.get("W1")
    document = database["publications"].find_one({"_id": "W1"})
    evidence = publications.get_evidence("W1")

    assert stored is not None and document is not None and evidence is not None
    assert stored.publication.citation_count == citations
    assert type(stored.publication.citation_count) is type(citations)
    # Stored explicitly: an unknown count is a null, not a missing key or a 0.
    assert "citation_count" in document["publication"]
    assert document["publication"]["citation_count"] == citations
    assert evidence.history[0].citation_count == citations


def test_unknown_becoming_zero_is_a_real_change(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    publications.upsert(make_record(citation_count=None), institution_id=SAARLAND)

    outcome = publications.upsert(
        make_record(citation_count=0), institution_id=SAARLAND
    )

    evidence = publications.get_evidence("W1")
    assert outcome.action == "updated"
    assert evidence is not None
    assert [version.citation_count for version in evidence.history] == [None, 0]


def test_unicode_survives_storage(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    title = "Schrödinger bridges — 量子 複雑性, تحليل البيانات, naïve 🧪 e\u0301"
    payload = {
        "display_name": title,
        "abstract_inverted_index": {"$5": [0], "e.g.": [1], "": [2], "ñ": [3]},
    }
    record = make_record(title=title, payload=payload)

    publications.upsert(record, institution_id=SAARLAND)

    stored = publications.get("W1")
    evidence = publications.get_evidence("W1")
    assert stored is not None and evidence is not None
    assert stored.publication.title == title
    assert evidence.sources[0].payload() == payload
    assert evidence.sources[0].sha256 == record.sources[0].sha256
    assert evidence.reconciliation == record.reconciliation


@pytest.mark.parametrize(
    "date",
    [
        None,
        PartialDate(year=2026),
        PartialDate(year=2026, month=2),
        PartialDate(year=2026, month=3, day=12),
    ],
)
def test_partial_dates_keep_their_precision(
    publications: PublicationRepository, make_record: MakeRecord, date: PartialDate
) -> None:
    publications.upsert(make_record(publication_date=date), institution_id=SAARLAND)

    stored = publications.get("W1")

    assert stored is not None
    assert stored.publication.publication_date == date


def test_optional_fields_survive_storage(
    publications: PublicationRepository,
) -> None:
    sparse = Publication(openalex_id="W9", doi_status="invalid", raw_doi="doi:oops")
    record = PublicationRecord(publication=sparse)

    publications.upsert(record, institution_id=SAARLAND)

    stored = publications.get("W9")
    assert stored is not None
    assert stored.publication == sparse
    assert stored.publication.title is None
    assert stored.publication.authors == ()


def test_quality_issues_and_field_evidence_are_not_dropped(
    publications: PublicationRepository, make_record: MakeRecord
) -> None:
    record = make_record(**NO_DOI, title=None)
    assert record.reconciliation is not None
    assert record.reconciliation.issues

    publications.upsert(record, institution_id=SAARLAND)

    evidence = publications.get_evidence("W1")
    assert evidence is not None and evidence.reconciliation is not None
    assert evidence.reconciliation.issues == record.reconciliation.issues
    assert evidence.reconciliation.fields == record.reconciliation.fields
    assert evidence.reconciliation.crossref == record.reconciliation.crossref


def test_timestamps_are_timezone_aware_utc(
    database: Database[Document], make_record: MakeRecord
) -> None:
    repository = PublicationRepository(database)  # real clock
    before = datetime.now(UTC) - timedelta(seconds=1)

    repository.upsert(make_record(), institution_id=SAARLAND)

    stored = repository.get("W1")
    evidence = repository.get_evidence("W1")
    assert stored is not None and evidence is not None
    moments = [
        stored.created_at,
        stored.updated_at,
        stored.last_seen_at,
        evidence.history[0].recorded_at,
        evidence.sources[0].retrieved_at,
    ]
    for moment in moments:
        assert moment is not None
        assert moment.utcoffset() == timedelta(0)
    assert before <= stored.created_at <= datetime.now(UTC) + timedelta(seconds=1)
    assert evidence.sources[0].retrieved_at == datetime(
        2026, 12, 20, 13, 18, tzinfo=UTC
    )


# --- concurrency and database failures -----------------------------------------


def in_parallel(actions: list[Callable[[], object]]) -> list[object]:
    """Run the actions at the same moment and return their results."""
    barrier = threading.Barrier(len(actions))
    results: list[object] = [None] * len(actions)

    def run(index: int) -> None:
        barrier.wait()
        try:
            results[index] = actions[index]()
        except Exception as exc:
            results[index] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(actions))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_concurrent_writers_create_one_publication(
    database: Database[Document], make_record: MakeRecord
) -> None:
    record = make_record()
    institutions = [f"I{number}" for number in range(8)]

    def writer(institution_id: str) -> Callable[[], object]:
        repository = PublicationRepository(database)
        return lambda: repository.upsert(record, institution_id=institution_id).action

    results = in_parallel([writer(institution_id) for institution_id in institutions])

    repository = PublicationRepository(database)
    stored = repository.get("W1")
    assert stored is not None
    assert results.count("inserted") == 1
    assert set(results) <= {"inserted", "updated"}
    assert repository.count() == 1
    assert sorted(stored.institution_ids) == institutions


def test_concurrent_writers_of_a_shared_doi_are_both_flagged(
    database: Database[Document], make_record: MakeRecord
) -> None:
    repository = PublicationRepository(database)
    for round_number in range(10):
        doi = f"10.5555/race-{round_number}"
        ids = [f"W{round_number}1", f"W{round_number}2"]
        records = [
            make_record(openalex_id=openalex_id, doi=doi, raw_doi=doi)
            for openalex_id in ids
        ]

        in_parallel(
            [
                lambda record=record: repository.upsert(record, institution_id="I1")  # type: ignore[misc]
                for record in records
            ]
        )

        flagged = {item.openalex_id for item in repository.identity_conflicts(ids)}
        assert flagged == set(ids)


def test_lost_insert_race_is_retried_as_an_update(
    publications: PublicationRepository,
    database: Database[Document],
    make_record: MakeRecord,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collection = database["publications"]
    real = collection.find_one_and_update
    upsert_attempts = 0

    def lose_once(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        nonlocal upsert_attempts
        if kwargs.get("upsert"):
            upsert_attempts += 1
            if upsert_attempts == 1:
                raise DuplicateKeyError("E11000 duplicate key error")
        return real(*args, **kwargs)

    monkeypatch.setattr(publications._collection, "find_one_and_update", lose_once)

    outcome = publications.upsert(make_record(), institution_id=SAARLAND)

    assert upsert_attempts == 2
    assert outcome.action == "inserted"
    assert publications.count() == 1


@pytest.mark.parametrize(
    "error",
    [
        DuplicateKeyError("E11000 duplicate key error"),
        OperationFailure("not authorized on researchlens to execute command"),
    ],
)
def test_database_errors_are_not_swallowed(
    publications: PublicationRepository,
    make_record: MakeRecord,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    real = publications._collection.find_one_and_update

    def fail(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        if kwargs.get("upsert"):
            raise error
        return real(*args, **kwargs)

    monkeypatch.setattr(publications._collection, "find_one_and_update", fail)

    with pytest.raises(type(error)):
        publications.upsert(make_record(), institution_id=SAARLAND)
    assert publications.count() == 0


# --- indexes ---------------------------------------------------------------------


def test_expected_indexes_exist(database: Database[Document]) -> None:
    publication_indexes = database["publications"].index_information()
    run_indexes = database["ingestion_runs"].index_information()

    assert sorted(publication_indexes) == [
        "_id_",
        "doi_lookup",
        "institution_year",
        "reconciliation_status",
        "year",
    ]
    assert "unique" not in publication_indexes["doi_lookup"]
    assert publication_indexes["doi_lookup"]["partialFilterExpression"] == {
        "publication.doi": {"$gt": ""}
    }
    assert publication_indexes["institution_year"]["key"] == [
        ("institution_ids", 1),
        ("publication.publication_year", 1),
    ]
    assert sorted(run_indexes) == ["_id_", "institution_history"]
    assert run_indexes["institution_history"]["key"] == [
        ("institution_id", 1),
        ("started_at", -1),
    ]


def winning_index(database: Database[Document], query: dict[str, Any]) -> str | None:
    plan = database["publications"].find(query).explain()["queryPlanner"]["winningPlan"]
    while "indexName" not in plan:
        if "inputStage" not in plan:
            return None
        plan = plan["inputStage"]
    name: str = plan["indexName"]
    return name


@pytest.mark.parametrize(
    ("query", "index"),
    [
        ({"publication.doi": "10.5555/w3"}, "doi_lookup"),
        ({"institution_ids": SAARLAND}, "institution_year"),
        (
            {"institution_ids": SAARLAND, "publication.publication_year": 2025},
            "institution_year",
        ),
        ({"publication.publication_year": 2025}, "year"),
        ({"reconciliation.status": "missing"}, "reconciliation_status"),
    ],
)
def test_queries_use_their_index(
    library: PublicationRepository,
    database: Database[Document],
    query: dict[str, Any],
    index: str,
) -> None:
    assert winning_index(database, query) == index


def test_source_record_fingerprint() -> None:
    first = SourceRecord.from_payload("openalex", {"b": 1, "a": "ü"})
    same = SourceRecord.from_payload("openalex", {"a": "ü", "b": 1})
    other = SourceRecord.from_payload("openalex", {"a": "ü", "b": 2})

    assert first.raw == '{"a": "ü", "b": 1}'
    assert first.sha256 == same.sha256 != other.sha256
    assert first.payload() == {"a": "ü", "b": 1}
