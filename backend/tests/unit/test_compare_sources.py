"""The exploratory comparison script, run offline against saved records."""

import importlib.util
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from researchlens_backend.ingestions.crossref import CrossrefClient

SCRIPTS = Path(__file__).parents[2] / "scripts"
RecordLoader = Callable[[str, str], dict[str, Any]]


class SavedCrossref(CrossrefClient):
    """Answers DOI lookups from saved records instead of the network."""

    def __init__(self, records: dict[str, dict[str, object]]) -> None:
        self._records = records

    def get_work(self, doi: str) -> dict[str, object] | None:  # type: ignore[override]
        return self._records.get(doi)


@pytest.fixture
def script(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "compare_sources", SCRIPTS / "compare_sources.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "sleep", lambda _seconds: None)
    return module


def table_rows(output: str) -> dict[str, list[str]]:
    """Map the first column (DOI) of each table row to its cells."""
    rows = [
        [cell.strip() for cell in line.strip("| ").split(" | ")]
        for line in output.splitlines()
        if line.startswith("| ") and not line.startswith(("| DOI", "| ---"))
    ]
    return {row[0]: row for row in rows}


def test_reference_records_are_classified_as_curated(
    script: ModuleType,
    real_record: RecordLoader,
    expected_outcomes: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    publications = [real_record("openalex", doi) for doi in expected_outcomes]
    crossref = SavedCrossref(
        {doi: real_record("crossref", doi) for doi in expected_outcomes}
    )

    script.reconcile(publications, crossref)

    output = capsys.readouterr().out
    rows = table_rows(output)
    for doi, expected in expected_outcomes.items():
        comparison = expected["comparison"]
        agrees = comparison == {"title": "Match", "year": "Match"}
        assert rows[doi][-2] == ("Match" if agrees else "Conflict")
        assert rows[doi][-1] == (
            f"Title: {comparison['title']}; year: {comparison['year']}"
        )
    assert "Metadata agreement:    2" in output
    assert "Disagreement:          3" in output
    assert "Total classified:      5/5" in output
    assert "Alzheimer\u2019s" in output


def test_records_without_usable_identifiers_are_reported(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    publications: list[dict[str, object]] = [
        {"id": "https://openalex.org/W1", "doi": None},
        {"id": "https://openalex.org/W2", "doi": "nonsense"},
        {"id": "https://openalex.org/W3", "doi": "https://doi.org/10.5555/unknown"},
        {"doi": "https://doi.org/10.5555/no-work-id"},
    ]

    script.reconcile(publications, SavedCrossref({}))

    output = capsys.readouterr().out
    details = [line.rsplit(" | ", 1)[-1].rstrip(" |") for line in output.splitlines()]
    assert details[2:6] == [
        "Missing DOI",
        "Invalid DOI",
        "Crossref record not found",
        "Invalid OpenAlex record",
    ]
    assert "Missing metadata:      4" in output
    assert "  Missing DOI: 1" in output
    assert "  Invalid DOI: 1" in output
    assert "  Crossref record not found: 1" in output
    assert "  Invalid OpenAlex record: 1" in output


def test_redirected_output_is_utf8_whatever_the_console_encoding() -> None:
    text = "Alzheimer\u2019s \u2014 \u00d6 \u674e"
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import compare_sources; "
        "compare_sources.use_utf8_stdout(); print(sys.argv[2])"
    )

    # cp1252 cannot encode U+674E: without the fix this process would crash.
    result = subprocess.run(
        [sys.executable, "-c", code, str(SCRIPTS), text],
        capture_output=True,
        check=True,
        env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
    )

    assert result.stdout.rstrip(b"\r\n") == text.encode("utf-8")
