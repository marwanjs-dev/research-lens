"""The complete ingestion workflow: scripted APIs, real MongoDB.

Every expected number below is worked out by hand from the scripted input in
the test itself, never taken from the service's output.
"""

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fake_sources import (
    API_KEY,
    HEIDELBERG_ID,
    SAARLAND_ID,
    FakeSources,
    Reply,
    crossref_record,
    institution,
    work,
)
from pydantic import SecretStr, ValidationError
from pymongo.database import Database
from pymongo.errors import AutoReconnect, PyMongoError
from tenacity import wait_none

from researchlens_backend import cli
from researchlens_backend.core.config import Settings
from researchlens_backend.core.logging import configure_logging
from researchlens_backend.db.mongodb import Document, create_client, get_database
from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.openalex import OpenAlexClient
from researchlens_backend.reconciliation.models import ClassificationCounts
from researchlens_backend.repositories import (
    CrossrefOutcomes,
    IngestionCounters,
    IngestionRun,
    IngestionRunRepository,
    InstitutionRepository,
    PublicationFilter,
    PublicationRecord,
    PublicationRepository,
    UpsertOutcome,
)
from researchlens_backend.services.ingestion import (
    AmbiguousInstitutionError,
    IngestionReport,
    IngestionRequest,
    IngestionService,
    InstitutionNotFoundError,
    SourceUnavailableError,
    build_ingestion_service,
)

pytestmark = pytest.mark.mongodb

REQUEST = IngestionRequest(
    institution_id=SAARLAND_ID, from_year=2024, to_year=2025, limit=100
)


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(OpenAlexClient._get.retry, "wait", wait_none())
    monkeypatch.setattr(CrossrefClient.get_work.retry, "wait", wait_none())


def service_for(
    database: Database[Document],
    sources: FakeSources,
    *,
    publications: PublicationRepository | None = None,
    now: Callable[[], datetime] | None = None,
) -> IngestionService:
    openalex, crossref = sources.clients()
    options: dict[str, Any] = {} if now is None else {"now": now}
    return IngestionService(
        openalex=openalex,
        crossref=crossref,
        institutions=InstitutionRepository(database),
        publications=publications or PublicationRepository(database),
        runs=IngestionRunRepository(database, **options),
        **options,
    )


def stored_ids(database: Database[Document], **filters: Any) -> list[str]:  # noqa: ANN401
    return [
        item.publication.openalex_id
        for item in PublicationRepository(database).list_publications(
            PublicationFilter(**filters), limit=200
        )
    ]


def check_identities(report: IngestionReport) -> None:
    """The counter relationships that must hold for every run."""
    counters = report.run.counters
    assert counters.retrieved == (
        counters.invalid
        + counters.duplicates
        + counters.processed
        + counters.persistence_failures
    )
    assert counters.normalized == counters.retrieved - counters.invalid
    assert counters.processed == (
        counters.inserted + counters.updated + counters.unchanged
    )
    assert sum(report.run.crossref_outcomes.model_dump().values()) == counters.processed
    assert report.run.reconciliation_outcomes.total == counters.processed
    assert report.quality.records_reconciled == counters.processed
    assert report.quality.records_rejected == counters.invalid


# --- complete workflows -------------------------------------------------------


def test_multiple_pages_are_retrieved_enriched_and_stored(
    database: Database[Document], caplog: pytest.LogCaptureFixture
) -> None:
    works = [work(number) for number in range(1, 6)]
    sources = FakeSources(works, page_size=2)
    configure_logging()
    caplog.set_level(logging.INFO)

    report = service_for(database, sources).run(REQUEST)

    run = report.run
    check_identities(report)
    assert run.status == "completed"
    assert (run.retrieval_stop, run.available, run.error) == ("exhausted", 5, None)
    assert (run.institution_id, run.year, run.to_year, run.record_limit) == (
        SAARLAND_ID,
        2024,
        2025,
        100,
    )
    assert run.counters == IngestionCounters(
        retrieved=5, normalized=5, processed=5, inserted=5
    )
    assert run.crossref_outcomes == CrossrefOutcomes(retrieved=5)
    assert run.reconciliation_outcomes == ClassificationCounts(match=5)
    assert (run.needs_review, run.rejections, run.source_failures) == (0, (), ())
    assert report.institution.name == "Saarland University"

    # Three pages were requested, each exactly once, in cursor order.
    assert [url.params["cursor"] for url in sources.works_requests] == [
        "*",
        "page-1",
        "page-2",
    ]
    assert sources.works_requests[0].params["filter"] == (
        f"institutions.id:{SAARLAND_ID},publication_year:2024|2025"
    )
    assert sources.crossref_requests == [f"10.5555/work-{n}" for n in range(1, 6)]

    # Everything retrieved is stored, with the payloads as evidence.
    assert stored_ids(database) == ["W1", "W2", "W3", "W4", "W5"]
    assert stored_ids(database, institution_id=SAARLAND_ID) == stored_ids(database)
    evidence = PublicationRepository(database).get_evidence("W3")
    assert evidence is not None
    assert {item.source: item.payload() for item in evidence.sources} == {
        "openalex": works[2],
        "crossref": crossref_record(works[2]),
    }
    stored = InstitutionRepository(database).get(SAARLAND_ID)
    assert stored is not None and stored.institution.ror == "01jdpyv68"
    assert IngestionRunRepository(database).get(run.run_id) == run

    # The API key travels in request URLs and must never surface.
    assert API_KEY not in caplog.text
    assert API_KEY not in report.model_dump_json()


@pytest.mark.parametrize(
    ("limit", "retrieved", "stop"),
    [
        (3, 3, "limit_reached"),
        (4, 4, "limit_reached"),
        (5, 5, "exhausted"),
        (9, 5, "exhausted"),
    ],
)
def test_limit_is_intentional_not_incomplete(
    database: Database[Document], limit: int, retrieved: int, stop: str
) -> None:
    sources = FakeSources([work(number) for number in range(1, 6)], page_size=2)
    request = REQUEST.model_copy(update={"limit": limit})

    report = service_for(database, sources).run(request)

    check_identities(report)
    assert report.run.status == "completed"
    assert report.run.retrieval_stop == stop
    assert report.run.available == 5
    assert report.run.counters.retrieved == retrieved
    assert stored_ids(database) == [f"W{n}" for n in range(1, retrieved + 1)]


def test_mixed_batch_is_counted_without_double_counting(
    database: Database[Document],
) -> None:
    works = [
        work(1),
        work(2, doi=None),  # no DOI: Crossref is not asked
        work(3),  # Crossref does not know this DOI
        {"doi": "https://doi.org/10.5555/no-id", "display_name": "No ID"},  # invalid
        work(5, doi="https://doi.org/10.5555/SHARED"),
        work(6, doi="doi:10.5555/shared"),  # other work ID, same DOI
        work(1),  # W1 again, on a later page
        work(7) | {"id": "https://openalex.org/A7"},  # an author ID: invalid
        work(8, year=2019),  # outside the requested years
    ]
    sources = FakeSources(
        works, page_size=4, crossref={"10.5555/work-3": None, "10.5555/shared": None}
    )

    report = service_for(database, sources).run(REQUEST)

    run = report.run
    check_identities(report)
    assert run.status == "completed"
    assert run.counters == IngestionCounters(
        retrieved=9,
        normalized=7,
        invalid=2,
        duplicates=1,
        processed=6,
        inserted=6,
        identity_conflicts=2,
    )
    assert run.crossref_outcomes == CrossrefOutcomes(
        retrieved=2, not_found=3, not_attempted=1
    )
    assert run.reconciliation_outcomes == ClassificationCounts(match=2, missing=4)
    assert run.duplicate_ids == ("W1",)
    assert [(item.identifier, item.reason) for item in run.rejections] == [
        (None, "OpenAlex work has no valid id"),
        ("https://openalex.org/A7", "OpenAlex work has no valid id"),
    ]
    assert sorted(
        (item.openalex_id, item.other_openalex_id) for item in run.identity_conflicts
    ) == [("W5", "W6"), ("W6", "W5")]
    assert stored_ids(database) == ["W1", "W2", "W3", "W5", "W6", "W8"]
    assert stored_ids(database, has_identity_conflict=True) == ["W5", "W6"]
    assert sources.crossref_requests.count("10.5555/work-1") == 1

    issues = {issue.code: issue.records for issue in report.quality.issues}
    assert issues["missing_doi"] == 1
    assert issues["publication_year_out_of_scope"] == 1
    assert report.quality.records_processed == 8  # 6 stored + 2 rejected


def test_repeated_ingestion_changes_nothing_then_updates_what_changed(
    database: Database[Document],
) -> None:
    works = [work(number) for number in range(1, 6)]
    sources = FakeSources(works, page_size=2)
    service = service_for(database, sources)

    first = service.run(REQUEST)
    second = service.run(REQUEST)
    works[3]["cited_by_count"] = 99
    third = service.run(REQUEST)

    assert [first.run.status, second.run.status, third.run.status] == ["completed"] * 3
    assert first.run.counters.inserted == 5
    assert second.run.counters == IngestionCounters(
        retrieved=5, normalized=5, processed=5, unchanged=5
    )
    assert third.run.counters == IngestionCounters(
        retrieved=5, normalized=5, processed=5, updated=1, unchanged=4
    )
    assert stored_ids(database) == ["W1", "W2", "W3", "W4", "W5"]
    publications = PublicationRepository(database)
    stored = publications.get("W4")
    evidence = publications.get_evidence("W4")
    assert stored is not None and evidence is not None
    assert stored.publication.citation_count == 99
    assert [version.citation_count for version in evidence.history] == [4, 99]
    original = evidence.original_sources[0].payload()
    assert isinstance(original, dict) and original["cited_by_count"] == 4
    assert len(IngestionRunRepository(database).list_runs()) == 3


def test_publication_shared_by_two_institutions_is_stored_once(
    database: Database[Document],
) -> None:
    shared = work(1, institutions=(SAARLAND_ID, HEIDELBERG_ID))
    saarland = FakeSources([shared, work(2)])
    heidelberg = FakeSources([shared, work(3, institutions=(HEIDELBERG_ID,))])

    service_for(database, saarland).run(REQUEST)
    report = service_for(database, heidelberg).run(
        REQUEST.model_copy(update={"institution_id": HEIDELBERG_ID})
    )

    assert report.run.counters.inserted == 1  # only W3 is new
    assert stored_ids(database) == ["W1", "W2", "W3"]
    assert stored_ids(database, institution_id=SAARLAND_ID) == ["W1", "W2"]
    assert stored_ids(database, institution_id=HEIDELBERG_ID) == ["W1", "W3"]
    stored = PublicationRepository(database).get("W1")
    assert stored is not None
    assert stored.institution_ids == (SAARLAND_ID, HEIDELBERG_ID)
    assert [
        item.institution.openalex_id
        for item in InstitutionRepository(database).list_institutions()
    ] == [HEIDELBERG_ID, SAARLAND_ID]
    runs = IngestionRunRepository(database)
    assert len(runs.list_runs(institution_id=HEIDELBERG_ID)) == 1


def test_requested_years_are_the_quality_scope(database: Database[Document]) -> None:
    sources = FakeSources([work(1, year=2024), work(2, year=2025), work(3, year=2023)])

    report = service_for(database, sources).run(REQUEST)

    issues = {issue.code: issue.records for issue in report.quality.issues}
    assert issues == {"publication_year_out_of_scope": 1}


# --- Crossref failures ---------------------------------------------------------


@pytest.mark.parametrize(
    ("replies", "detail"),
    [
        ([503, 503, 503], "HTTP 503"),
        ([429, 429, 429], "HTTP 429"),
        ([httpx.ReadTimeout("slow")] * 3, "ReadTimeout"),
        ([{"unexpected": "shape"}], "unexpected response structure"),
        ([{"message": {"DOI": "10.5555/other"}}], "Crossref returned a mismatched DOI"),
        ([{"message": {"DOI": "10.5555/work-2", "title": 7}}], None),
    ],
)
def test_failed_crossref_lookup_makes_the_run_partial(
    database: Database[Document], replies: list[Any], detail: str | None
) -> None:
    sources = FakeSources([work(1), work(2), work(3)])
    sources.crossref_replies["10.5555/work-2"] = list(replies)

    report = service_for(database, sources).run(REQUEST)

    run = report.run
    check_identities(report)
    if detail is None:
        # A record Crossref did return, with one unusable field, is still used.
        assert run.status == "completed"
        return
    assert run.status == "partially_completed"
    assert run.error == "1 Crossref lookup(s) failed"
    assert run.retrieval_stop == "exhausted"
    assert run.counters == IngestionCounters(
        retrieved=3, normalized=3, processed=3, inserted=3
    )
    assert run.crossref_outcomes == CrossrefOutcomes(retrieved=2, error=1)
    assert run.reconciliation_outcomes == ClassificationCounts(
        match=2, retrieval_error=1
    )
    assert [
        (item.source, item.identifier, item.detail) for item in run.source_failures
    ] == [("crossref", "10.5555/work-2", detail)]
    # The publication is stored, marked as unverified rather than as agreeing.
    assert stored_ids(database, status="retrieval_error") == ["W2"]
    assert sources.crossref_requests.count("10.5555/work-2") == len(replies)


def test_crossref_recovering_within_the_retries_is_a_complete_run(
    database: Database[Document],
) -> None:
    sources = FakeSources([work(1)])
    sources.crossref_replies["10.5555/work-1"] = [503, httpx.ConnectError("down")]

    report = service_for(database, sources).run(REQUEST)

    assert report.run.status == "completed"
    assert report.run.crossref_outcomes == CrossrefOutcomes(retrieved=1)
    assert len(sources.crossref_requests) == 3


def test_rerun_after_a_crossref_outage_completes_the_evidence(
    database: Database[Document],
) -> None:
    sources = FakeSources([work(1), work(2)])
    sources.crossref_replies["10.5555/work-2"] = [503, 503, 503]
    service = service_for(database, sources)

    assert service.run(REQUEST).run.status == "partially_completed"
    report = service.run(REQUEST)

    assert report.run.status == "completed"
    assert report.run.counters == IngestionCounters(
        retrieved=2, normalized=2, processed=2, updated=1, unchanged=1
    )
    assert stored_ids(database, status="match") == ["W1", "W2"]


# --- OpenAlex failures ----------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "requests", "message"),
    [
        (401, 1, "OpenAlex: HTTP 401"),
        (403, 1, "OpenAlex: HTTP 403"),
        (429, 3, "OpenAlex: HTTP 429"),
        (500, 3, "OpenAlex: HTTP 500"),
        (httpx.ConnectTimeout("slow"), 3, "OpenAlex: ConnectTimeout"),
    ],
)
def test_first_page_failure_fails_the_run(
    database: Database[Document],
    reply: Reply,
    requests: int,
    message: str,
) -> None:
    sources = FakeSources([work(1), work(2)])
    sources.openalex_replies[0] = [reply] * 3

    report = service_for(database, sources).run(REQUEST)

    run = report.run
    check_identities(report)
    assert (run.status, run.error, run.retrieval_stop) == (
        "failed",
        message,
        "source_error",
    )
    assert run.counters == IngestionCounters()
    assert run.available is None
    assert [(item.source, item.detail) for item in run.source_failures] == [
        ("openalex", message.removeprefix("OpenAlex: "))
    ]
    assert len(sources.works_requests) == requests
    assert stored_ids(database) == []
    assert API_KEY not in report.model_dump_json()


@pytest.mark.parametrize("failing_page", [1, 2])
def test_failure_on_a_later_page_keeps_earlier_pages_and_is_partial(
    database: Database[Document], failing_page: int
) -> None:
    sources = FakeSources([work(number) for number in range(1, 6)], page_size=2)
    sources.openalex_replies[failing_page] = [503, 503, 503]

    report = service_for(database, sources).run(REQUEST)

    run = report.run
    check_identities(report)
    kept = failing_page * 2
    assert (run.status, run.error, run.retrieval_stop) == (
        "partially_completed",
        "OpenAlex: HTTP 503",
        "source_error",
    )
    assert run.available == 5
    assert run.counters.retrieved == run.counters.inserted == kept
    assert stored_ids(database) == [f"W{n}" for n in range(1, kept + 1)]


def test_rate_limit_that_clears_within_the_retries_is_invisible(
    database: Database[Document],
) -> None:
    sources = FakeSources([work(number) for number in range(1, 5)], page_size=2)
    sources.openalex_replies[1] = [429, 429]

    report = service_for(database, sources).run(REQUEST)

    assert report.run.status == "completed"
    assert report.run.counters.inserted == 4
    assert len(sources.works_requests) == 4  # page 0, page 1 three times


def test_repeated_cursor_stops_retrieval(database: Database[Document]) -> None:
    sources = FakeSources([work(number) for number in range(1, 6)], page_size=2)
    sources.repeat_cursor = True

    report = service_for(database, sources).run(REQUEST)

    assert (report.run.status, report.run.error) == (
        "partially_completed",
        "OpenAlex: Repeated OpenAlex pagination cursor",
    )
    assert stored_ids(database) == ["W1", "W2"]
    assert len(sources.works_requests) == 1


def test_page_with_a_malformed_item_is_an_unexpected_structure(
    database: Database[Document],
) -> None:
    sources = FakeSources([work(1), work(2), "not an object", work(4)], page_size=2)

    report = service_for(database, sources).run(REQUEST)

    # The second page cannot be trusted as a whole; the first one is kept.
    assert (report.run.status, report.run.error) == (
        "partially_completed",
        "OpenAlex: unexpected response structure",
    )
    assert stored_ids(database) == ["W1", "W2"]


def test_unexpected_openalex_structure_fails_the_run(
    database: Database[Document],
) -> None:
    sources = FakeSources([work(1)])
    sources.openalex_replies[0] = [{"results": "not a list"}]

    report = service_for(database, sources).run(REQUEST)

    assert (report.run.status, report.run.error) == (
        "failed",
        "OpenAlex: unexpected response structure",
    )


# --- failures before a run exists ----------------------------------------------


def test_unknown_institution_starts_nothing(database: Database[Document]) -> None:
    service = service_for(database, FakeSources([work(1)]))

    with pytest.raises(InstitutionNotFoundError, match="I999"):
        service.run(REQUEST.model_copy(update={"institution_id": "I999"}))

    assert IngestionRunRepository(database).list_runs() == ()
    assert InstitutionRepository(database).list_institutions() == ()


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (401, "OpenAlex: HTTP 401"),
        (httpx.ReadTimeout("slow"), "OpenAlex: ReadTimeout"),
        (
            {"id": "https://openalex.org/I1"},
            "OpenAlex returned a different institution",
        ),
        ({"display_name": "no id"}, "OpenAlex: OpenAlex institution has no valid ID"),
    ],
)
def test_unresolvable_institution_starts_nothing(
    database: Database[Document],
    reply: Reply,
    message: str,
) -> None:
    sources = FakeSources([work(1)])
    sources.institution_replies = [reply] * 3
    service = service_for(database, sources)

    with pytest.raises(SourceUnavailableError) as raised:
        service.run(REQUEST)

    assert str(raised.value) == message
    assert API_KEY not in str(raised.value)
    assert IngestionRunRepository(database).list_runs() == ()
    assert sources.works_requests == []


# --- database failures -----------------------------------------------------------


class FailingPublications(PublicationRepository):
    """Loses its database connection when asked to store certain records."""

    def __init__(self, database: Database[Document], fail_on: set[str]) -> None:
        super().__init__(database)
        self.fail_on = fail_on

    def upsert(
        self,
        record: PublicationRecord,
        *,
        institution_id: str,
        run_id: str | None = None,
    ) -> UpsertOutcome:
        if record.publication.openalex_id in self.fail_on:
            raise AutoReconnect("connection closed")
        return super().upsert(record, institution_id=institution_id, run_id=run_id)


def test_database_failure_mid_run_is_partial_and_recoverable(
    database: Database[Document],
) -> None:
    sources = FakeSources(
        [work(1), work(2), work(3), work(3), {"no": "id"}, work(6), work(7)],
        page_size=6,
    )
    failing = FailingPublications(database, {"W3"})

    report = service_for(database, sources, publications=failing).run(REQUEST)

    run = report.run
    check_identities(report)
    assert (run.status, run.retrieval_stop) == ("partially_completed", "database_error")
    assert run.error == "AutoReconnect while storing W3"
    # Page 1 held 6 records: 1 invalid, 1 repeat, W1 and W2 stored, W3 and W6
    # not stored. Page 2 (W7) was never requested.
    assert run.counters == IngestionCounters(
        retrieved=6,
        normalized=5,
        invalid=1,
        duplicates=1,
        processed=2,
        inserted=2,
        persistence_failures=2,
    )
    assert stored_ids(database) == ["W1", "W2"]
    assert len(sources.works_requests) == 1

    repeated = service_for(database, sources).run(REQUEST)

    assert repeated.run.status == "completed"
    assert repeated.run.counters.inserted == 3
    assert repeated.run.counters.unchanged == 2
    assert stored_ids(database) == ["W1", "W2", "W3", "W6", "W7"]


def test_database_failure_on_the_first_record_fails_the_run(
    database: Database[Document],
) -> None:
    failing = FailingPublications(database, {"W1"})

    report = service_for(
        database, FakeSources([work(1), work(2)]), publications=failing
    ).run(REQUEST)

    assert report.run.status == "failed"
    assert report.run.counters == IngestionCounters(
        retrieved=2, normalized=2, persistence_failures=2
    )


def test_unreachable_database_raises_before_any_retrieval() -> None:
    config = Settings(
        mongodb_host="127.0.0.1",
        mongodb_port=1,
        mongodb_username=None,
        mongodb_password=None,
        mongodb_server_selection_timeout_ms=300,
        mongodb_connect_timeout_ms=300,
        mongodb_operation_timeout_ms=600,
    )
    sources = FakeSources([work(1)])

    with create_client(config) as client:
        service = service_for(get_database(client, config), sources)
        with pytest.raises(PyMongoError):
            service.run(REQUEST)

    assert sources.works_requests == []


# --- interrupted runs -----------------------------------------------------------


@pytest.fixture
def clock() -> Iterator[list[datetime]]:
    yield [datetime(2026, 12, 20, 12, 0, tzinfo=UTC)]


def test_run_abandoned_by_a_dead_process_is_marked_interrupted(
    database: Database[Document], clock: list[datetime]
) -> None:
    def now() -> datetime:
        return clock[0]

    runs = IngestionRunRepository(database, now)
    abandoned = runs.create(SAARLAND_ID, year=2025, record_limit=20)
    runs.record_progress(abandoned.run_id, IngestionCounters(retrieved=7, processed=7))
    clock[0] += timedelta(minutes=10)
    recent = runs.create(SAARLAND_ID, year=2025, record_limit=20)
    clock[0] += timedelta(minutes=10)  # abandoned: 20 min silent; recent: 10 min

    report = service_for(database, FakeSources([work(1)]), now=now).run(REQUEST)

    old = runs.get(abandoned.run_id)
    young = runs.get(recent.run_id)
    assert old is not None and young is not None
    assert old.status == "interrupted"
    assert old.error == "No progress was recorded; the process probably stopped."
    assert old.completed_at == clock[0]
    assert old.counters.processed == 7  # what it had recorded is kept
    assert young.status == "running"
    assert report.run.status == "completed"
    # An interrupted run is final.
    assert runs.interrupt_stale(timedelta(minutes=15)) == 0
    clock[0] += timedelta(hours=1)
    assert runs.interrupt_stale(timedelta(minutes=15)) == 1
    assert [run.status for run in runs.list_runs()].count("interrupted") == 2
    assert report.run.status == "completed"
    assert runs.count() == 3
    assert runs.count(institution_id="I404") == 0


# --- choosing an institution ------------------------------------------------------


def test_search_returns_canonical_institutions(database: Database[Document]) -> None:
    sources = FakeSources([])
    sources.search_results = [
        institution(SAARLAND_ID, "Saarland University"),
        {"display_name": "no id"},
        "junk",
        institution("I5", "Saarland University Medical Center"),
    ]
    service = service_for(database, sources)

    found = service.search_institutions("saarland")

    assert [(item.openalex_id, item.name) for item in found] == [
        (SAARLAND_ID, "Saarland University"),
        ("I5", "Saarland University Medical Center"),
    ]
    # One name matches exactly, so the choice is unambiguous.
    assert service.select_institution("saarland university").openalex_id == SAARLAND_ID
    with pytest.raises(AmbiguousInstitutionError) as raised:
        service.select_institution("saarland")
    assert [item.openalex_id for item in raised.value.candidates] == [SAARLAND_ID, "I5"]

    sources.search_results = [institution("I5", "Saarland University Medical Center")]
    assert service.select_institution("saarland").openalex_id == "I5"
    sources.search_results = []
    with pytest.raises(InstitutionNotFoundError):
        service.select_institution("nowhere")


# --- command line ------------------------------------------------------------------


def run_cli(
    monkeypatch: pytest.MonkeyPatch,
    test_settings: Settings,
    database: Database[Document],
    sources: FakeSources,
    arguments: list[str],
) -> int:
    config = test_settings.model_copy(update={"mongodb_database": database.name})
    monkeypatch.setattr(cli, "Settings", lambda: config)
    monkeypatch.setattr(
        cli,
        "build_ingestion_service",
        lambda *args, **kwargs: service_for(database, sources),
    )
    return cli.main(arguments)


def test_cli_runs_the_same_service(
    database: Database[Document],
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sources = FakeSources([work(1), work(2, doi=None), {"no": "id"}])
    arguments = ["ingest", "--institution-id", SAARLAND_ID, "--from-year", "2025"]

    code = run_cli(monkeypatch, test_settings, database, sources, arguments)

    output = capsys.readouterr().out
    assert code == 0
    assert "Status           completed" in output
    assert "Period / limit   2025 / 20" in output
    assert "retrieved              3" in output
    assert "invalid (rejected)   1" in output
    assert "inserted / updated / unchanged   2 / 0 / 0" in output
    assert "retrieved=1, not_found=0, error=0, not_attempted=1" in output
    assert "rejected None: OpenAlex work has no valid id" in output
    assert stored_ids(database) == ["W1", "W2"]

    code = run_cli(
        monkeypatch, test_settings, database, sources, [*arguments, "--json"]
    )
    report = IngestionReport.model_validate_json(capsys.readouterr().out)
    assert code == 0
    assert report.run.counters.unchanged == 2


def test_cli_exit_codes_and_messages(
    database: Database[Document],
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sources = FakeSources([work(1)])
    sources.search_results = [
        institution(SAARLAND_ID, "Saarland University"),
        institution("I5", "Saarland University Medical Center"),
    ]

    def run(*arguments: str) -> tuple[int, str]:
        code = run_cli(monkeypatch, test_settings, database, sources, list(arguments))
        return code, capsys.readouterr().out

    assert run("search", "saarland") == (
        0,
        f"{SAARLAND_ID}  Saarland University  (DE)\n"
        "I5  Saarland University Medical Center  (DE)\n",
    )
    code, output = run(
        "ingest", "--institution-name", "saarland", "--from-year", "2025"
    )
    assert code == 2 and "Choose one with --institution-id" in output
    code, output = run(
        "ingest", "--institution-name", "Saarland University", "--from-year", "2025"
    )
    assert code == 0
    code, output = run("ingest", "--institution-id", "I999", "--from-year", "2025")
    assert (code, output) == (
        2,
        "ingestion could not start: OpenAlex has no institution I999\n",
    )
    code, output = run(
        "ingest", "--institution-id", SAARLAND_ID, "--from-year", "2025", "--limit", "0"
    )
    assert code == 2 and "invalid request" in output
    sources.openalex_replies[0] = [401]
    code, output = run("ingest", "--institution-id", SAARLAND_ID, "--from-year", "2025")
    assert code == 1 and "Status           failed (OpenAlex: HTTP 401)" in output


# --- request validation -------------------------------------------------------------


def test_request_accepts_an_id_or_its_url() -> None:
    request = IngestionRequest(
        institution_id="https://openalex.org/i91712215",
        from_year=2025,
        to_year=2025,
        limit=1,
    )

    assert request.institution_id == SAARLAND_ID


@pytest.mark.parametrize(
    "changes",
    [
        {"institution_id": "W123"},
        {"institution_id": "Saarland"},
        {"from_year": 2026},  # after to_year
        {"from_year": 1990},  # spans more than 30 years
        {"from_year": 1800},
        {"to_year": 2200},
        {"limit": 0},
        {"limit": 501},
    ],
)
def test_invalid_requests_are_rejected(changes: dict[str, Any]) -> None:
    fields = {
        "institution_id": SAARLAND_ID,
        "from_year": 2024,
        "to_year": 2025,
        "limit": 20,
        **changes,
    }

    with pytest.raises(ValidationError):
        IngestionRequest.model_validate(fields)


# --- remaining paths -----------------------------------------------------------------


def test_search_failure_is_reported_without_details(
    database: Database[Document],
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"}, request=request)

    http = httpx.Client(
        base_url="https://api.openalex.org", transport=httpx.MockTransport(refuse)
    )
    service = IngestionService(
        openalex=OpenAlexClient(client=http, api_key=API_KEY),
        crossref=FakeSources([]).clients()[1],
        institutions=InstitutionRepository(database),
        publications=PublicationRepository(database),
        runs=IngestionRunRepository(database),
    )

    with pytest.raises(SourceUnavailableError) as raised:
        service.search_institutions("saarland")

    assert str(raised.value) == "OpenAlex: HTTP 403"


class UnwritableRuns(IngestionRunRepository):
    """Can start a run but loses the database before recording progress."""

    def record_progress(self, *args: Any, **kwargs: Any) -> IngestionRun:  # noqa: ANN401
        raise AutoReconnect("connection closed")


def test_run_that_cannot_be_recorded_raises_and_stays_running(
    database: Database[Document], caplog: pytest.LogCaptureFixture
) -> None:
    openalex, crossref = FakeSources([work(1)]).clients()
    service = IngestionService(
        openalex=openalex,
        crossref=crossref,
        institutions=InstitutionRepository(database),
        publications=PublicationRepository(database),
        runs=UnwritableRuns(database),
        crossref_delay=0.5,
        sleep=lambda seconds: None,
    )

    with pytest.raises(PyMongoError):
        service.run(REQUEST)

    (run,) = IngestionRunRepository(database).list_runs()
    assert run.status == "running"  # later closed by interrupt_stale
    assert f"ingestion_run_not_finalised run_id={run.run_id}" in caplog.text


def test_crossref_lookups_are_paced(database: Database[Document]) -> None:
    pauses: list[float] = []
    openalex, crossref = FakeSources([work(1), work(2, doi=None), work(3)]).clients()
    service = IngestionService(
        openalex=openalex,
        crossref=crossref,
        institutions=InstitutionRepository(database),
        publications=PublicationRepository(database),
        runs=IngestionRunRepository(database),
        crossref_delay=0.25,
        sleep=pauses.append,
    )

    service.run(REQUEST)

    assert pauses == [0.25, 0.25]  # one per lookup; none for the work without DOI


def test_service_is_assembled_from_settings(
    database: Database[Document], test_settings: Settings
) -> None:
    sources = FakeSources([work(1)])
    openalex, crossref = sources.clients()
    config = test_settings.model_copy(
        update={
            "openalex_api_key": SecretStr(API_KEY),
            "crossref_request_delay": 0.0,
        }
    )

    service = build_ingestion_service(
        config,
        openalex_http=openalex._client,
        crossref_http=crossref._client,
        database=database,
    )

    assert service.run(REQUEST).run.status == "completed"
    assert stored_ids(database) == ["W1"]
