import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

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

FIXTURES = Path(__file__).parent / "fixtures"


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
