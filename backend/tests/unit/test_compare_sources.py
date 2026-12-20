"""The comparison script, run offline against saved records."""

import importlib.util
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.pubmed import PubMedClient

SCRIPTS = Path(__file__).parents[2] / "scripts"
RecordLoader = Callable[[str, str], dict[str, Any]]


class SavedCrossref(CrossrefClient):
    """Answers DOI lookups from saved records instead of the network."""

    def __init__(self, records: dict[str, dict[str, object]]) -> None:
        self._records = records

    def get_work(self, doi: str) -> dict[str, object] | None:  # type: ignore[override]
        if doi.endswith("/unreachable"):
            raise httpx.ConnectTimeout("simulated outage")
        return self._records.get(doi)


class SavedPubMed(PubMedClient):
    """Answers evidence lookups from saved summaries instead of the network."""

    def __init__(self, summaries: dict[str, dict[str, Any] | None]) -> None:
        self._summaries = summaries
        self.requested: list[str] = []

    def get_summary(self, doi: str) -> dict[str, object] | None:  # type: ignore[override]
        self.requested.append(doi)
        if doi not in self._summaries:
            raise httpx.ConnectTimeout("simulated outage")
        return self._summaries[doi]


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


def statuses(results: Sequence[Any]) -> dict[str, str]:
    return {result.publication.doi: result.status for result in results}


def test_real_records_with_pubmed_evidence(
    script: ModuleType,
    real_record: RecordLoader,
    pubmed_summaries: dict[str, dict[str, Any] | None],
    expected_reconciliation: dict[str, Any],
) -> None:
    dois = list(expected_reconciliation)
    pubmed = SavedPubMed(pubmed_summaries)

    results, report, notes = script.reconcile_sample(
        [real_record("openalex", doi) for doi in dois],
        SavedCrossref({doi: real_record("crossref", doi) for doi in dois}),
        pubmed,
    )

    assert statuses(results) == {
        doi: expected_reconciliation[doi]["with_pubmed"]["status"] for doi in dois
    }
    # Evidence is requested only for the three records that needed review.
    assert sorted(pubmed.requested) == [
        "10.1016/j.jacc.2025.07.049",
        "10.1016/j.physrep.2025.11.001",
        "10.1056/nejmoa2515458",
    ]
    assert notes == [
        "PubMed does not index 10.1016/j.physrep.2025.11.001; no external evidence."
    ]
    assert report.records_processed == 5
    assert report.crossref_retrieved == 5
    assert report.status_counts.match == 1
    assert report.status_counts.equivalent == 1
    assert report.status_counts.explained_difference == 2
    assert report.status_counts.conflict == 1
    assert report.needs_review == 1


def test_real_records_without_evidence(
    script: ModuleType,
    real_record: RecordLoader,
    expected_reconciliation: dict[str, Any],
) -> None:
    dois = list(expected_reconciliation)

    results, report, notes = script.reconcile_sample(
        [real_record("openalex", doi) for doi in dois],
        SavedCrossref({doi: real_record("crossref", doi) for doi in dois}),
        None,
    )

    assert statuses(results) == {
        doi: expected_reconciliation[doi]["without_evidence"]["status"] for doi in dois
    }
    assert report.status_counts.conflict == 3
    assert report.needs_review == 3
    assert notes == []


def test_unavailable_sources_are_reported_not_hidden(script: ModuleType) -> None:
    publications: list[dict[str, object]] = [
        {"id": "https://openalex.org/W1", "doi": None},
        {"id": "https://openalex.org/W2", "doi": "nonsense"},
        {"id": "https://openalex.org/W3", "doi": "https://doi.org/10.5555/unknown"},
        {"id": "https://openalex.org/W4", "doi": "https://doi.org/10.5555/unreachable"},
        {"doi": "https://doi.org/10.5555/no-work-id"},
        {
            "id": "https://openalex.org/W5",
            "doi": "https://doi.org/10.5555/abc",
            "display_name": "One title",
        },
    ]
    crossref = SavedCrossref(
        {"10.5555/abc": {"DOI": "10.5555/abc", "title": ["Another title"]}}
    )

    results, report, notes = script.reconcile_sample(
        publications, crossref, SavedPubMed({})
    )

    assert [
        (r.publication.openalex_id, r.crossref.status, r.status) for r in results
    ] == [
        ("W1", "not_attempted", "missing"),
        ("W2", "not_attempted", "invalid"),
        ("W3", "not_found", "missing"),
        ("W4", "error", "retrieval_error"),
        ("W5", "retrieved", "conflict"),
    ]
    assert results[3].crossref.detail == "ConnectTimeout"
    assert notes == [
        "Rejected an OpenAlex record: OpenAlex work has no valid id",
        "PubMed evidence unavailable for 10.5555/abc: ConnectTimeout",
    ]
    assert report.records_processed == 6
    assert report.records_rejected == 1
    assert report.records_reconciled == 5
    assert report.crossref_errors == 1
    assert report.crossref_not_found == 1
    assert report.crossref_not_attempted == 2


def test_printed_output(
    script: ModuleType,
    real_record: RecordLoader,
    pubmed_summaries: dict[str, dict[str, Any] | None],
    expected_reconciliation: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    dois = list(expected_reconciliation)
    results, report, _ = script.reconcile_sample(
        [real_record("openalex", doi) for doi in dois],
        SavedCrossref({doi: real_record("crossref", doi) for doi in dois}),
        SavedPubMed(pubmed_summaries),
    )

    script.print_results(results)
    script.print_report(report)

    output = capsys.readouterr().out
    assert "Alzheimer\u2019s" in output
    assert (
        "- 10.1016/j.physrep.2025.11.001 | publication_year: conflict [manual review]"
        in output
    )
    assert "- 10.1056/nejmoa2515458 | publication_year: explained_difference" in output
    assert "    evidence (pubmed): Electronic publication date = 2025-12-06" in output
    assert "Quality report — 5 records processed" in output
    assert "    explained_difference: 2" in output
    assert "  Requiring manual review: 1" in output
    assert "compared 5; agreement rate 80.0%; unresolved rate 0.0%" in output
    assert "compared 5; agreement rate 60.0%; unresolved rate 20.0%" in output
    assert "not proof of accuracy" in output


def test_printed_output_for_an_empty_dataset(
    script: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    results, report, notes = script.reconcile_sample([], SavedCrossref({}), None)

    script.print_results(results)
    script.print_report(report)

    output = capsys.readouterr().out
    assert (results, notes) == ((), [])
    assert "Quality report — 0 records processed" in output
    assert "agreement rate n/a" in output
    assert "- none" in output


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
