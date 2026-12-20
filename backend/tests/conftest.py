import importlib.util
import json
import os
import sys
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pymongo import MongoClient
from pymongo.database import Database

from researchlens_backend.core.config import Settings
from researchlens_backend.db.indexes import ensure_indexes
from researchlens_backend.db.mongodb import Document, check_mongodb, create_client
from researchlens_backend.models import (
    Author,
    CrossrefMetadata,
    Institution,
    PartialDate,
    Publication,
    Source,
    SourceRetrieval,
    Topic,
)
from researchlens_backend.reconciliation import reconcile_publication
from researchlens_backend.repositories import (
    IngestionRunRepository,
    InstitutionRepository,
    PublicationRecord,
    PublicationRepository,
    SourceRecord,
)

FIXTURES = Path(__file__).parent / "fixtures"
TEST_DATABASE_PREFIX = "researchlens_test_"


def _load(relative_path: str) -> Any:  # noqa: ANN401
    return json.loads((FIXTURES / relative_path).read_text(encoding="utf-8"))


@pytest.fixture
def openalex_complete() -> dict[str, Any]:
    """A fresh copy of the synthetic OpenAlex work with every field present."""
    record: dict[str, Any] = _load("synthetic/openalex_complete.json")
    return record


@pytest.fixture
def crossref_complete() -> dict[str, Any]:
    """A fresh copy of the synthetic Crossref work with every field present."""
    record: dict[str, Any] = _load("synthetic/crossref_complete.json")
    return record


@pytest.fixture
def real_record() -> Callable[[str, str], dict[str, Any]]:
    """Load the original API record for (source, doi) from the real fixtures."""

    def load(source: str, doi: str) -> dict[str, Any]:
        record: dict[str, Any] = _load(f"real/{source}_{doi.replace('/', '_')}.json")[
            "record"
        ]
        return record

    return load


@pytest.fixture
def expected_outcomes() -> dict[str, Any]:
    """Hand-curated expectations for the real records, keyed by DOI."""
    outcomes: dict[str, Any] = _load("real/expected_outcomes.json")
    del outcomes["_about"]
    return outcomes


@pytest.fixture
def expected_reconciliation() -> dict[str, Any]:
    """Hand-curated reconciliation outcomes for the real records, keyed by DOI."""
    outcomes: dict[str, Any] = _load("real/expected_reconciliation.json")
    del outcomes["_about"]
    return outcomes


@pytest.fixture
def expected_persistence() -> dict[str, Any]:
    """Hand-written expectations for storing the golden dataset."""
    expectations: dict[str, Any] = _load("golden_persistence_expected.json")
    del expectations["_about"]
    return expectations


@pytest.fixture
def pubmed_summaries() -> dict[str, dict[str, Any] | None]:
    """Saved PubMed summaries keyed by DOI; None where PubMed has no record."""
    summaries: dict[str, dict[str, Any] | None] = _load("real/pubmed_evidence.json")[
        "record"
    ]
    return summaries


@pytest.fixture
def retrieved() -> SourceRetrieval:
    """The outcome of a successful Crossref lookup."""
    return SourceRetrieval(source="crossref", status="retrieved")


@pytest.fixture
def make_publication() -> Callable[..., Publication]:
    """Build a complete, issue-free synthetic Publication; keywords override."""

    def build(**overrides: object) -> Publication:
        fields: dict[str, object] = {
            "openalex_id": "W1",
            "doi": "10.5555/abc",
            "doi_status": "valid",
            "raw_doi": "https://doi.org/10.5555/abc",
            "title": "A study of things",
            "publication_year": 2025,
            "publication_date": PartialDate(year=2025, month=3, day=1),
            "citation_count": 4,
            "publication_type": "article",
            "source": Source(openalex_id="S1", name="Journal of Things"),
            "authors": (
                Author(
                    openalex_id="A1",
                    name="Ada Example",
                    institutions=(Institution(openalex_id="I91712215"),),
                ),
            ),
            "topics": (Topic(openalex_id="T1", name="Things"),),
        }
        return Publication.model_validate({**fields, **overrides})

    return build


@pytest.fixture
def make_crossref() -> Callable[..., CrossrefMetadata]:
    """Build synthetic CrossrefMetadata agreeing with make_publication()."""

    def build(**overrides: object) -> CrossrefMetadata:
        fields: dict[str, object] = {
            "doi": "10.5555/abc",
            "raw_doi": "10.5555/abc",
            "title": "A study of things",
            "published": PartialDate(year=2025, month=3, day=1),
            "published_print": PartialDate(year=2025, month=3, day=1),
            "issued": PartialDate(year=2025, month=3, day=1),
        }
        return CrossrefMetadata.model_validate({**fields, **overrides})

    return build


@pytest.fixture
def make_record(
    make_publication: Callable[..., Publication],
    make_crossref: Callable[..., CrossrefMetadata],
    retrieved: SourceRetrieval,
) -> Callable[..., PublicationRecord]:
    """Build a storable record: publication, reconciliation and source payloads.

    Keywords override publication fields. The Crossref record follows the
    publication's DOI, title and date, so the reconciliation status is
    "match" unless a test arranges otherwise; without a DOI it is "missing".
    """

    def build(
        *, payload: dict[str, Any] | None = None, **overrides: object
    ) -> PublicationRecord:
        year = overrides.get("publication_year")
        if isinstance(year, int) and "publication_date" not in overrides:
            overrides["publication_date"] = PartialDate(year=year, month=3, day=1)
        publication = make_publication(**overrides)
        if publication.doi is None:
            result = reconcile_publication(
                publication, SourceRetrieval(source="crossref", status="not_attempted")
            )
        else:
            result = reconcile_publication(
                publication,
                retrieved,
                make_crossref(
                    doi=publication.doi,
                    raw_doi=publication.doi,
                    title=publication.title,
                    published=publication.publication_date,
                    published_print=publication.publication_date,
                    issued=publication.publication_date,
                ),
            )
        if payload is None:
            payload = {
                "id": f"https://openalex.org/{publication.openalex_id}",
                "doi": publication.raw_doi,
                "display_name": publication.title,
                "cited_by_count": publication.citation_count,
            }
        source = SourceRecord.from_payload(
            "openalex",
            payload,
            record_id=publication.openalex_id,
            retrieved_at=datetime(2026, 12, 20, 13, 18, tzinfo=UTC),
        )
        return PublicationRecord(
            publication=publication, reconciliation=result, sources=(source,)
        )

    return build


# --- real MongoDB ------------------------------------------------------------
#
# Tests marked "mongodb" talk to a dedicated throwaway MongoDB server (the
# ``mongodb-test`` Compose service: in-memory storage, published on
# 127.0.0.1:27018 only). Every test gets its own freshly created database named
# ``researchlens_test_<random>`` and drops it afterwards. The ResearchLens
# application database lives on a different server that is not reachable from
# the host at all.
#
# Without the test server those tests are skipped with a reason. Set
# RESEARCHLENS_REQUIRE_TEST_MONGODB=1 (as the quality gate does) to turn a
# missing server into a failure instead.


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    """Settings that point at the throwaway test server, never at the app's."""
    return Settings(
        mongodb_host=os.environ.get("RESEARCHLENS_TEST_MONGODB_HOST", "127.0.0.1"),
        mongodb_port=int(os.environ.get("RESEARCHLENS_TEST_MONGODB_PORT", "27018")),
        mongodb_database=f"{TEST_DATABASE_PREFIX}default",
        mongodb_username=None,
        mongodb_password=None,
        mongodb_server_selection_timeout_ms=2000,
    )


@pytest.fixture(scope="session")
def mongo_client(test_settings: Settings) -> Iterator[MongoClient[Document]]:
    with create_client(test_settings) as client:
        if not check_mongodb(client):
            reason = (
                "test MongoDB is not reachable on "
                f"{test_settings.mongodb_host}:{test_settings.mongodb_port}; start "
                "it with: docker compose --profile test up -d mongodb-test"
            )
            if os.environ.get("RESEARCHLENS_REQUIRE_TEST_MONGODB") == "1":
                pytest.fail(reason)
            pytest.skip(reason)
        yield client


@pytest.fixture
def database(mongo_client: MongoClient[Document]) -> Iterator[Database[Document]]:
    """A new, empty, indexed database that exists only for one test."""
    name = f"{TEST_DATABASE_PREFIX}{uuid.uuid4().hex}"
    database = mongo_client[name]
    ensure_indexes(database)
    yield database
    assert database.name.startswith(TEST_DATABASE_PREFIX)
    mongo_client.drop_database(database.name)


@pytest.fixture
def clock() -> Callable[[], datetime]:
    """A clock that advances one minute per reading, for exact assertions."""
    current = datetime(2026, 1, 1, tzinfo=UTC) - timedelta(minutes=1)

    def now() -> datetime:
        nonlocal current
        current += timedelta(minutes=1)
        return current

    return now


@pytest.fixture
def institutions(
    database: Database[Document], clock: Callable[[], datetime]
) -> InstitutionRepository:
    return InstitutionRepository(database, clock)


@pytest.fixture
def publications(
    database: Database[Document], clock: Callable[[], datetime]
) -> PublicationRepository:
    return PublicationRepository(database, clock)


@pytest.fixture
def runs(
    database: Database[Document], clock: Callable[[], datetime]
) -> IngestionRunRepository:
    return IngestionRunRepository(database, clock)


@pytest.fixture(scope="session")
def golden() -> ModuleType:
    """scripts/persist_golden_dataset.py, loaded as a module."""
    script = Path(__file__).parents[1] / "scripts" / "persist_golden_dataset.py"
    spec = importlib.util.spec_from_file_location("persist_golden_dataset", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def expected_analytics() -> dict[str, Any]:
    """Hand-calculated analytics for the golden dataset."""
    expectations: dict[str, Any] = _load("golden_analytics_expected.json")
    del expectations["_about"]
    return expectations


@pytest.fixture
def golden_database(
    golden: ModuleType, database: Database[Document]
) -> Database[Document]:
    """The golden dataset for Saarland; three records shared with a partner."""
    dataset = golden.load_dataset()
    golden.ingest(database, dataset)
    shared = [
        record
        for record in dataset
        if record.openalex["id"].rsplit("/", 1)[-1] in golden.SHARED_WITH_PARTNER
    ]
    golden.ingest(database, shared, golden.PARTNER_ID)
    return database
