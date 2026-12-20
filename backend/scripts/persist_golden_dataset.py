"""Store the golden dataset in a throwaway MongoDB and show what happens.

The dataset is 20 publications built only from saved fixtures (5 real
OpenAlex/Crossref/PubMed records and 15 synthetic ones), so nothing here
talks to OpenAlex or Crossref. It is used by the integration tests and can be
run by hand:

    docker compose --profile test up -d mongodb-test
    uv run python scripts/persist_golden_dataset.py experiment

Commands:
    experiment  run five ingestions into a fresh database and print the counts
    store       store the dataset once in --database and print its fingerprint
    verify      print the fingerprint of what --database holds now

Safety: this script connects without credentials to the test MongoDB only and
refuses any database whose name does not start with "researchlens_test_". It
cannot reach the ResearchLens application database.
"""

import argparse
import copy
import hashlib
import io
import json
import sys
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pymongo import MongoClient
from pymongo.database import Database

from researchlens_backend.db.indexes import ensure_indexes
from researchlens_backend.models import (
    CrossrefMetadata,
    ExternalEvidence,
    Institution,
    Publication,
    SourceRetrieval,
)
from researchlens_backend.normalization import (
    NormalizationError,
    normalize_crossref,
    normalize_openalex,
    normalize_pubmed,
)
from researchlens_backend.reconciliation import (
    IngestionScope,
    flag_duplicates,
    reconcile_publication,
)
from researchlens_backend.repositories import (
    IngestionRun,
    IngestionRunRepository,
    InstitutionRepository,
    PublicationRecord,
    PublicationRepository,
    SourceRecord,
    store_batch,
)

FIXTURES = Path(__file__).parents[1] / "tests" / "fixtures"
TEST_DATABASE_PREFIX = "researchlens_test_"

SAARLAND_ID = "I91712215"
PARTNER_ID = "I3000000002"  # "Institut für Beispiele" in the synthetic fixture
YEAR = 2025
SHARED_WITH_PARTNER = ("W1000000001", "W1000000002", "W1000000003")
SYNTHETIC_RETRIEVED_AT = datetime(2026, 12, 20, tzinfo=UTC)

REAL_DOIS = (
    "10.1016/j.physrep.2025.11.001",
    "10.1056/nejmoa2515458",
    "10.1001/jama.2025.3833",
    "10.1016/j.jacc.2025.07.049",
    "10.1038/s41746-025-01583-5",
)


@dataclass(frozen=True)
class RawRecord:
    """The saved API payloads for one publication."""

    openalex: dict[str, Any]
    crossref: dict[str, Any] | None
    pubmed: dict[str, Any] | None
    retrieved_at: datetime


def _load(relative_path: str) -> Any:  # noqa: ANN401
    return json.loads((FIXTURES / relative_path).read_text(encoding="utf-8"))


def _real_records() -> list[RawRecord]:
    pubmed = _load("real/pubmed_evidence.json")["record"]
    records = []
    for doi in REAL_DOIS:
        name = doi.replace("/", "_")
        openalex = _load(f"real/openalex_{name}.json")
        crossref = _load(f"real/crossref_{name}.json")
        records.append(
            RawRecord(
                openalex=openalex["record"],
                crossref=crossref["record"],
                pubmed=pubmed[doi],
                retrieved_at=datetime.fromisoformat(
                    openalex["provenance"]["retrieved_at"]
                ),
            )
        )
    return records


def _synthetic_records() -> list[RawRecord]:
    """Fifteen variations of the synthetic fixture, one per case to cover.

    1-4    the fixture pair as it is: Crossref has a subtitle and an online
           year before the print year; zero citations
    5-9    plain agreement in title and date
    10-11  no DOI at all
    12     citation count unknown (null), otherwise plain agreement
    13     valid DOI that Crossref does not know
    14-15  two different work IDs carrying the same DOI, written differently
    """
    base_openalex = _load("synthetic/openalex_complete.json")
    base_crossref = _load("synthetic/crossref_complete.json")
    records = []
    for number in range(1, 16):
        doi = f"10.5555/synthetic.example-{number}"
        openalex = copy.deepcopy(base_openalex)
        openalex["id"] = f"https://openalex.org/W{1000000000 + number}"
        openalex["doi"] = f"https://doi.org/{doi}"
        # The batch is ingested for Saarland University.
        institution = openalex["authorships"][0]["institutions"][0]
        institution["id"] = f"https://openalex.org/{SAARLAND_ID}"
        crossref: dict[str, Any] | None = copy.deepcopy(base_crossref)
        assert crossref is not None
        crossref["DOI"] = doi

        if number >= 5:
            title = f"Synthetic study number {number}"
            day = {"date-parts": [[YEAR, 3, 1]]}
            openalex.update(
                display_name=title,
                publication_year=YEAR,
                publication_date=f"{YEAR}-03-01",
                cited_by_count=number,
            )
            crossref = {
                "DOI": doi,
                "title": [title],
                "published": day,
                "published-print": day,
                "issued": day,
            }
        if number in (10, 11):
            openalex["doi"] = None
            crossref = None
        if number == 12:
            openalex["cited_by_count"] = None
        if number == 13:
            crossref = None
        if number == 14:
            openalex["doi"] = "https://doi.org/10.5555/SYNTHETIC.SHARED"
            crossref["DOI"] = "10.5555/synthetic.shared"
        if number == 15:
            openalex["doi"] = "doi:10.5555/synthetic.shared"
            crossref["DOI"] = "10.5555/synthetic.shared"

        records.append(
            RawRecord(
                openalex=openalex,
                crossref=crossref,
                pubmed=None,
                retrieved_at=SYNTHETIC_RETRIEVED_AT,
            )
        )
    return records


def load_dataset() -> list[RawRecord]:
    """The 20 golden records: 5 real followed by 15 synthetic."""
    return [*_real_records(), *_synthetic_records()]


UPDATED_CITATIONS = (
    "W4416221185",
    "W4417078037",
    "W4408974044",
    "W4414867270",
    "W4410259030",
    "W1000000001",  # 0 -> 3
    "W1000000012",  # unknown -> 3
)


def with_updated_citations(dataset: Sequence[RawRecord]) -> list[RawRecord]:
    """The dataset as a later retrieval would see it: 7 records gained 3 citations."""
    updated = []
    for record in dataset:
        openalex = copy.deepcopy(record.openalex)
        if openalex["id"].rsplit("/", 1)[-1] in UPDATED_CITATIONS:
            openalex["cited_by_count"] = (openalex["cited_by_count"] or 0) + 3
        updated.append(
            RawRecord(openalex, record.crossref, record.pubmed, record.retrieved_at)
        )
    return updated


def build_records(
    dataset: Sequence[RawRecord], scope: IngestionScope
) -> tuple[list[PublicationRecord], int]:
    """Normalise and reconcile the payloads; returns records and rejected count.

    PubMed is consulted only when the first comparison needs review, exactly
    as scripts/compare_sources.py does.
    """
    prepared: list[
        tuple[Publication, list[SourceRecord], tuple[ExternalEvidence, ...]]
    ] = []
    results = []
    rejected = 0
    for raw in dataset:
        try:
            publication = normalize_openalex(raw.openalex)
        except NormalizationError:
            rejected += 1
            continue
        sources = [
            SourceRecord.from_payload(
                "openalex",
                raw.openalex,
                record_id=publication.openalex_id,
                retrieved_at=raw.retrieved_at,
            )
        ]
        metadata: CrossrefMetadata | None = None
        if publication.doi is None:
            retrieval = SourceRetrieval(source="crossref", status="not_attempted")
        elif raw.crossref is None:
            retrieval = SourceRetrieval(source="crossref", status="not_found")
        else:
            retrieval = SourceRetrieval(source="crossref", status="retrieved")
            metadata = normalize_crossref(raw.crossref)
            sources.append(
                SourceRecord.from_payload(
                    "crossref",
                    raw.crossref,
                    record_id=metadata.doi,
                    retrieved_at=raw.retrieved_at,
                )
            )
        result = reconcile_publication(publication, retrieval, metadata, scope=scope)
        external: tuple[ExternalEvidence, ...] = ()
        if result.needs_review and raw.pubmed is not None and publication.doi:
            evidence = normalize_pubmed(publication.doi, raw.pubmed)
            result = reconcile_publication(
                publication, retrieval, metadata, evidence, scope
            )
            external = (evidence,)
            sources.append(
                SourceRecord.from_payload(
                    "pubmed",
                    raw.pubmed,
                    record_id=evidence.record_id,
                    retrieved_at=raw.retrieved_at,
                )
            )
        prepared.append((publication, sources, external))
        results.append(result)

    records = [
        PublicationRecord(
            publication=publication,
            reconciliation=result,
            sources=tuple(sources),
            external_evidence=external,
        )
        for (publication, sources, external), result in zip(
            prepared, flag_duplicates(results), strict=True
        )
    ]
    return records, rejected


def find_institution(
    records: Sequence[PublicationRecord], openalex_id: str
) -> Institution:
    """The institution as the publications' own affiliations describe it."""
    for record in records:
        for author in record.publication.authors:
            for institution in author.institutions:
                if institution.openalex_id == openalex_id:
                    return institution
    raise LookupError(f"no publication is affiliated with {openalex_id}")


def ingest(
    database: Database[dict[str, Any]],
    dataset: Sequence[RawRecord],
    institution_id: str = SAARLAND_ID,
) -> IngestionRun:
    """Store one batch for one institution as one ingestion run."""
    scope = IngestionScope(institution_id=institution_id, year=YEAR)
    records, rejected = build_records(dataset, scope)
    return store_batch(
        records,
        institution=find_institution(records, institution_id),
        institutions=InstitutionRepository(database),
        publications=PublicationRepository(database),
        runs=IngestionRunRepository(database),
        year=YEAR,
        record_limit=len(dataset),
        invalid=rejected,
    )


def run_experiment(
    database: Database[dict[str, Any]],
) -> Iterator[tuple[str, IngestionRun]]:
    """Five ingestions that together exercise every counter, one at a time."""
    dataset = load_dataset()
    updated = with_updated_citations(dataset)
    shared = [
        record
        for record in updated
        if record.openalex["id"].rsplit("/", 1)[-1] in SHARED_WITH_PARTNER
    ]
    without_id = RawRecord({"doi": "x"}, None, None, SYNTHETIC_RETRIEVED_AT)
    dirty = [*updated[:3], updated[0], without_id]

    yield "1 first ingestion", ingest(database, dataset)
    yield "2 same records again", ingest(database, dataset)
    yield "3 seven citation counts changed", ingest(database, updated)
    yield "4 partner institution, 3 shared", ingest(database, shared, PARTNER_ID)
    yield "5 one duplicate, one invalid", ingest(database, dirty)


def fingerprint(database: Database[dict[str, Any]]) -> tuple[int, str]:
    """Number of stored publications and a digest of everything stored for them."""
    repository = PublicationRepository(database)
    count = repository.count()
    digest = hashlib.sha256()
    for stored in repository.list_publications(limit=200):
        evidence = repository.get_evidence(stored.publication.openalex_id)
        assert evidence is not None
        digest.update(stored.model_dump_json().encode("utf-8"))
        digest.update(evidence.model_dump_json().encode("utf-8"))
    return count, digest.hexdigest()


def connect(host: str, port: int) -> MongoClient[dict[str, Any]]:
    return MongoClient(
        host=host, port=port, serverSelectionTimeoutMS=3000, tz_aware=True
    )


def test_database(
    client: MongoClient[dict[str, Any]], name: str
) -> Database[dict[str, Any]]:
    if not name.startswith(TEST_DATABASE_PREFIX):
        raise ValueError(f"database name must start with {TEST_DATABASE_PREFIX!r}")
    database = client[name]
    ensure_indexes(database)
    return database


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["experiment", "store", "verify"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=27018)
    parser.add_argument("--database", default=None)
    options = parser.parse_args(arguments)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    with connect(options.host, options.port) as client:
        if options.command == "experiment":
            name = options.database or f"{TEST_DATABASE_PREFIX}{uuid.uuid4().hex}"
            database = test_database(client, name)
            try:
                header = (
                    f"{'ingestion':<34}{'retr':>5}{'proc':>5}{'ins':>5}{'upd':>5}"
                    f"{'same':>5}{'dup':>5}{'inv':>5}{'confl':>6}{'stored':>7}"
                )
                print(header)
                for label, run in run_experiment(database):
                    c = run.counters
                    stored = PublicationRepository(database).count()
                    print(
                        f"{label:<34}{c.retrieved:>5}{c.processed:>5}{c.inserted:>5}"
                        f"{c.updated:>5}{c.unchanged:>5}{c.duplicates:>5}"
                        f"{c.invalid:>5}{c.identity_conflicts:>6}{stored:>7}"
                        f"  {run.status}"
                    )
            finally:
                client.drop_database(name)
            return 0

        if options.database is None:
            parser.error("--database is required for store and verify")
        database = test_database(client, options.database)
        if options.command == "store":
            run = ingest(database, load_dataset())
            print(f"run {run.status}: inserted={run.counters.inserted}")
        count, digest = fingerprint(database)
        print(f"publications={count} fingerprint={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
