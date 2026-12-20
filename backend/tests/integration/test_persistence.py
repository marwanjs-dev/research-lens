"""Storing whole batches: the golden dataset, idempotency and failures."""

import importlib.util
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pymongo.database import Database
from pymongo.errors import AutoReconnect, PyMongoError

from researchlens_backend.db.mongodb import Document
from researchlens_backend.models import Institution
from researchlens_backend.normalization import normalize_openalex
from researchlens_backend.repositories import (
    IngestionCounters,
    IngestionRun,
    IngestionRunRepository,
    InstitutionRepository,
    PublicationFilter,
    PublicationRecord,
    PublicationRepository,
    SourceFailure,
    UpsertOutcome,
    store_batch,
)

pytestmark = pytest.mark.mongodb

SCRIPT = Path(__file__).parents[2] / "scripts" / "persist_golden_dataset.py"
MakeRecord = Callable[..., PublicationRecord]
RecordLoader = Callable[[str, str], dict[str, Any]]
SAARLAND = Institution(openalex_id="I91712215", name="Saarland University")
PARTNER_ID = "I3000000002"
COUNTERS = tuple(IngestionCounters.model_fields)


@pytest.fixture(scope="module")
def golden() -> ModuleType:
    """The golden dataset script, loaded as a module."""
    spec = importlib.util.spec_from_file_location("persist_golden_dataset", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def expected(expected_persistence: dict[str, Any]) -> dict[str, Any]:
    dataset: dict[str, Any] = expected_persistence["dataset"]
    return dataset


def ids(
    database: Database[Document], filters: PublicationFilter | None = None
) -> list[str]:
    return [
        item.publication.openalex_id
        for item in PublicationRepository(database).list_publications(
            filters, limit=200
        )
    ]


# --- golden dataset ---------------------------------------------------------------


def test_five_ingestions_produce_the_expected_counts(
    golden: ModuleType,
    database: Database[Document],
    expected_persistence: dict[str, Any],
) -> None:
    publications = PublicationRepository(database)
    actual = []
    for _label, run in golden.run_experiment(database):
        assert run.status == "completed"
        assert run.completed_at is not None
        counters = run.counters
        assert counters.retrieved == (
            counters.processed
            + counters.duplicates
            + counters.invalid
            + counters.persistence_failures
        )
        assert counters.normalized == counters.retrieved - counters.invalid
        assert counters.processed == (
            counters.inserted + counters.updated + counters.unchanged
        )
        actual.append({**counters.model_dump(), "stored_after": publications.count()})

    wanted = [
        {name: run[name] for name in (*COUNTERS, "stored_after")}
        for run in expected_persistence["runs"]
    ]
    assert actual == wanted


def test_golden_dataset_is_stored_as_designed(
    golden: ModuleType, database: Database[Document], expected: dict[str, Any]
) -> None:
    golden.ingest(database, golden.load_dataset())
    publications = PublicationRepository(database)
    stored = publications.list_publications(limit=200)

    assert publications.count() == len(stored) == expected["publications"]
    assert len({item.publication.openalex_id for item in stored}) == 20
    dois = [item.publication.doi for item in stored]
    assert sum(doi is not None for doi in dois) == expected["with_doi"]
    assert dois.count(None) == expected["without_doi"]
    assert len({doi for doi in dois if doi}) == expected["distinct_dois"]
    assert [
        item.publication.openalex_id
        for item in stored
        if item.publication.citation_count is None
    ] == expected["citation_count_unknown"]
    assert [
        item.publication.openalex_id
        for item in stored
        if item.publication.citation_count == 0
    ] == expected["citation_count_zero"]
    assert [
        item.publication.openalex_id for item in stored if item.needs_review
    ] == expected["needs_review"]
    for item in stored:
        assert item.institution_ids == ("I91712215",)

    for year, count in expected["by_year"].items():
        assert publications.count(PublicationFilter(year=int(year))) == count
    for status, count in expected["by_status"].items():
        assert publications.count(PublicationFilter(status=status)) == count
    assert sum(expected["by_status"].values()) == 20
    assert (
        ids(
            database,
            PublicationFilter(institution_id="I91712215", year=2025, status="conflict"),
        )
        == expected["saarland_2025_conflicts"]
    )


def test_shared_doi_in_the_golden_dataset_is_kept_apart_and_flagged(
    golden: ModuleType, database: Database[Document], expected: dict[str, Any]
) -> None:
    run = golden.ingest(database, golden.load_dataset())
    publications = PublicationRepository(database)
    shared = expected["shared_doi"]

    found = publications.find_by_doi(f"https://doi.org/{shared['doi'].upper()}")

    assert [item.publication.openalex_id for item in found] == shared["openalex_ids"]
    for item, other in zip(found, reversed(shared["openalex_ids"]), strict=True):
        assert [
            (conflict.kind, conflict.other_openalex_id)
            for conflict in item.identity_conflicts
        ] == [("shared_doi", other)]
    assert (
        sorted(conflict.openalex_id for conflict in run.identity_conflicts)
        == (shared["openalex_ids"])
    )
    flagged = [
        item.publication.openalex_id
        for item in publications.list_publications(limit=200)
        if item.identity_conflicts
    ]
    assert flagged == shared["openalex_ids"]


def test_real_records_keep_their_metadata_and_evidence(
    golden: ModuleType,
    database: Database[Document],
    expected: dict[str, Any],
    real_record: RecordLoader,
    expected_outcomes: dict[str, Any],
    expected_reconciliation: dict[str, Any],
) -> None:
    golden.ingest(database, golden.load_dataset())
    publications = PublicationRepository(database)

    for doi in golden.REAL_DOIS:
        curated = expected_outcomes[doi]["openalex"]
        (stored,) = publications.find_by_doi(doi)
        openalex_id = stored.publication.openalex_id
        evidence = publications.get_evidence(openalex_id)
        assert evidence is not None and evidence.reconciliation is not None

        # Canonical metadata: equal to an independent normalisation of the
        # saved API record, and to the hand-curated values.
        assert stored.publication == normalize_openalex(real_record("openalex", doi))
        assert openalex_id == curated["openalex_id"]
        assert stored.publication.title == curated["title"]
        assert stored.publication.citation_count == curated["citation_count"]
        assert stored.publication.publication_year == curated["publication_year"]
        assert len(stored.publication.authors) == curated["author_count"]

        # Original source payloads, unchanged.
        payloads = {item.source: item.payload() for item in evidence.sources}
        assert payloads["openalex"] == real_record("openalex", doi)
        assert payloads["crossref"] == real_record("crossref", doi)
        assert evidence.original_sources == evidence.sources
        assert ("pubmed" in payloads) == (openalex_id in expected["pubmed_evidence"])
        assert len(evidence.external_evidence) == int("pubmed" in payloads)
        for source in evidence.sources:
            assert source.retrieved_at is not None

        # Reconciliation outcome, as curated in Milestone B.
        curated_result = expected_reconciliation[doi]["with_pubmed"]
        result = evidence.reconciliation
        assert stored.reconciliation_status == result.status == curated_result["status"]
        assert (
            stored.needs_review is result.needs_review is curated_result["needs_review"]
        )
        assert {
            name: result.field(name).classification
            for name in ("doi", "title", "publication_year")
        } == {
            name: curated_result[name] for name in ("doi", "title", "publication_year")
        }
        assert result.crossref.status == "retrieved"
        assert result.crossref_metadata is not None


def test_updated_citations_remain_traceable_to_the_original_evidence(
    golden: ModuleType,
    database: Database[Document],
    real_record: RecordLoader,
) -> None:
    dataset = golden.load_dataset()
    golden.ingest(database, dataset)
    golden.ingest(database, dataset)
    third = golden.ingest(database, golden.with_updated_citations(dataset))
    publications = PublicationRepository(database)

    def history(openalex_id: str) -> list[int | None]:
        evidence = publications.get_evidence(openalex_id)
        assert evidence is not None
        return [version.citation_count for version in evidence.history]

    assert history("W4416221185") == [164, 167]
    assert history("W1000000001") == [0, 3]
    assert history("W1000000012") == [None, 3]
    assert history("W1000000005") == [5]

    changed = publications.get("W4416221185")
    untouched = publications.get("W1000000005")
    evidence = publications.get_evidence("W4416221185")
    assert changed is not None and untouched is not None and evidence is not None
    assert changed.publication.citation_count == 167
    assert changed.updated_at > changed.created_at
    assert changed.last_run_id == third.run_id != changed.first_run_id
    assert untouched.updated_at == untouched.created_at
    assert untouched.last_run_id == third.run_id
    original = {item.source: item.payload() for item in evidence.original_sources}
    latest = {item.source: item.payload() for item in evidence.sources}
    doi = "10.1016/j.physrep.2025.11.001"
    assert original["openalex"] == real_record("openalex", doi)
    assert isinstance(latest["openalex"], dict)
    assert latest["openalex"]["cited_by_count"] == 167
    assert evidence.history[0].run_id == changed.first_run_id
    assert evidence.history[1].run_id == third.run_id


def test_whole_experiment_leaves_consistent_institutions_and_runs(
    golden: ModuleType, database: Database[Document]
) -> None:
    runs = [run for _label, run in golden.run_experiment(database)]
    publications = PublicationRepository(database)
    institutions = InstitutionRepository(database)
    history = IngestionRunRepository(database)

    saarland = PublicationFilter(institution_id="I91712215")
    partner = PublicationFilter(institution_id=PARTNER_ID)
    assert publications.count() == publications.count(saarland) == 20
    assert ids(database, partner) == list(golden.SHARED_WITH_PARTNER)
    for openalex_id in golden.SHARED_WITH_PARTNER:
        stored = publications.get(openalex_id)
        assert stored is not None
        assert stored.institution_ids == ("I91712215", PARTNER_ID)

    names = {
        item.institution.openalex_id: item.institution.name
        for item in institutions.list_institutions()
    }
    assert names == {
        "I91712215": "Saarland University",
        PARTNER_ID: "Institut für Beispiele",
    }

    assert [run.run_id for run in history.list_runs()] == [
        run.run_id for run in reversed(runs)
    ]
    assert [run.run_id for run in history.list_runs(institution_id=PARTNER_ID)] == [
        runs[3].run_id
    ]
    assert (runs[4].year, runs[4].record_limit) == (2025, 5)
    assert runs[4].duplicate_ids == ("W4416221185",)
    # The record that arrived twice keeps the evidence that it did.
    evidence = publications.get_evidence("W4416221185")
    assert evidence is not None and evidence.reconciliation is not None
    assert "duplicate_openalex_id" in [
        issue.code for issue in evidence.reconciliation.issues
    ]

    # A later Saarland ingestion that changes the shared publications again
    # must not cost the partner institution its association.
    again = golden.ingest(database, golden.load_dataset())
    assert again.counters.updated >= len(golden.SHARED_WITH_PARTNER)
    assert ids(database, partner) == list(golden.SHARED_WITH_PARTNER)
    assert publications.count() == publications.count(saarland) == 20


def test_fingerprint_is_stable_and_sensitive(
    golden: ModuleType, database: Database[Document]
) -> None:
    dataset = golden.load_dataset()
    golden.ingest(database, dataset)
    first = golden.fingerprint(database)

    assert golden.fingerprint(database) == first
    assert first[0] == 20
    golden.ingest(database, golden.with_updated_citations(dataset))
    assert golden.fingerprint(database)[1] != first[1]


def test_script_refuses_databases_that_are_not_test_databases(
    golden: ModuleType, database: Database[Document]
) -> None:
    with pytest.raises(ValueError, match="researchlens_test_"):
        golden.test_database(database.client, "researchlens")
    with pytest.raises(SystemExit):
        golden.main(["store"])


# --- batches ----------------------------------------------------------------------


def store(
    database: Database[Document],
    records: list[PublicationRecord],
    publications: PublicationRepository | None = None,
    runs: IngestionRunRepository | None = None,
    **options: Any,  # noqa: ANN401
) -> IngestionRun:
    return store_batch(
        records,
        institution=SAARLAND,
        institutions=InstitutionRepository(database),
        publications=publications or PublicationRepository(database),
        runs=runs or IngestionRunRepository(database),
        **options,
    )


def five(make_record: MakeRecord) -> list[PublicationRecord]:
    return [
        make_record(openalex_id=f"W{n}", doi=f"10.5555/w{n}", raw_doi=f"10.5555/w{n}")
        for n in range(1, 6)
    ]


def test_batch_counts_duplicates_invalid_records_and_source_failures(
    database: Database[Document], make_record: MakeRecord
) -> None:
    records = five(make_record)
    failure = SourceFailure(source="crossref", identifier="10.5555/w9", detail="503")

    run = store(
        database,
        [*records, records[1], records[1], records[4]],
        year=2025,
        record_limit=10,
        invalid=2,
        source_failures=[failure],
    )

    assert run.status == "completed"
    assert run.counters == IngestionCounters(
        retrieved=10, normalized=8, processed=5, inserted=5, duplicates=3, invalid=2
    )
    assert run.duplicate_ids == ("W2", "W2", "W5")
    assert run.source_failures == (failure,)
    assert (run.institution_id, run.year, run.record_limit) == ("I91712215", 2025, 10)
    assert PublicationRepository(database).count() == 5
    assert IngestionRunRepository(database).get(run.run_id) == run
    assert InstitutionRepository(database).get("I91712215") is not None


def test_empty_batch_completes(database: Database[Document]) -> None:
    run = store(database, [])

    assert run.status == "completed"
    assert run.counters == IngestionCounters()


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
            raise AutoReconnect("connection closed: mongodb://user:hunter2@db:27017")
        return super().upsert(record, institution_id=institution_id, run_id=run_id)


def test_database_failure_during_a_batch_is_recorded_and_recoverable(
    database: Database[Document],
    make_record: MakeRecord,
    caplog: pytest.LogCaptureFixture,
) -> None:
    records = five(make_record)
    caplog.set_level(logging.INFO)

    interrupted = store(database, records, FailingPublications(database, {"W3"}))

    assert interrupted.status == "partially_completed"
    assert interrupted.error == "AutoReconnect while storing W3"
    assert interrupted.completed_at is not None
    assert interrupted.counters == IngestionCounters(
        retrieved=5, normalized=5, processed=2, inserted=2, persistence_failures=3
    )
    assert ids(database) == ["W1", "W2"]
    # The driver's message (which may hold connection details) is not kept.
    assert "hunter2" not in interrupted.model_dump_json()
    assert "hunter2" not in caplog.text
    assert f"database_failure run_id={interrupted.run_id} openalex_id=W3" in caplog.text

    # Running the same batch again finishes the job without duplicating.
    repeated = store(database, records)

    assert repeated.status == "completed"
    assert repeated.counters == IngestionCounters(
        retrieved=5, normalized=5, processed=5, inserted=3, unchanged=2
    )
    assert ids(database) == ["W1", "W2", "W3", "W4", "W5"]
    statuses = [run.status for run in IngestionRunRepository(database).list_runs()]
    assert sorted(statuses) == ["completed", "partially_completed"]


def test_batch_that_stores_nothing_is_failed(
    database: Database[Document], make_record: MakeRecord
) -> None:
    run = store(database, five(make_record), FailingPublications(database, {"W1"}))

    assert run.status == "failed"
    assert run.error == "AutoReconnect while storing W1"
    assert run.counters == IngestionCounters(
        retrieved=5, normalized=5, persistence_failures=5
    )
    assert PublicationRepository(database).count() == 0


class UnwritableRuns(IngestionRunRepository):
    """Can start a run but loses the database before it can finish it."""

    def record_progress(self, *args: Any, **kwargs: Any) -> IngestionRun:  # noqa: ANN401
        raise AutoReconnect("connection closed")


def test_run_that_cannot_be_finalised_raises_and_stays_visible(
    database: Database[Document],
    make_record: MakeRecord,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with pytest.raises(PyMongoError):
        store(database, five(make_record), runs=UnwritableRuns(database))

    (run,) = IngestionRunRepository(database).list_runs()
    assert run.status == "running"
    assert run.completed_at is None
    assert f"ingestion_run_not_finalised run_id={run.run_id}" in caplog.text
    # The publications themselves were stored and a rerun is safe.
    assert PublicationRepository(database).count() == 5


def test_logs_summarise_without_raw_documents(
    database: Database[Document],
    make_record: MakeRecord,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    records = [
        make_record(openalex_id="W1", title="Confidential title one"),
        make_record(openalex_id="W2", title="Confidential title two"),
    ]

    run = store(database, [*records, records[0]])

    text = caplog.text
    assert f"ingestion_run_started run_id={run.run_id} institution_id=I91712215" in text
    assert "publication_stored openalex_id=W1 action=inserted" in text
    assert f"duplicate_input run_id={run.run_id} openalex_id=W1" in text
    assert "identity_conflict kind=shared_doi openalex_id=W2 doi=10.5555/abc" in text
    assert (
        f"ingestion_run_finished run_id={run.run_id} status=completed retrieved=3 "
        "processed=2 inserted=2 updated=0 unchanged=0 duplicates=1 invalid=0 "
        "identity_conflicts=2"
    ) in text
    assert "Confidential" not in text
    assert "cited_by_count" not in text
