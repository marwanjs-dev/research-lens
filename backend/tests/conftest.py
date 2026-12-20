import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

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
