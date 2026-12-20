"""PubMed evidence: the client (offline) and the normalizer."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from tenacity import wait_none

from researchlens_backend.ingestions.pubmed import PubMedClient
from researchlens_backend.models import ExternalEvidence, PartialDate
from researchlens_backend.normalization import NormalizationError, normalize_pubmed

DOI = "10.1056/nejmoa2515458"
SUMMARY = {
    "uid": "41358601",
    "title": "Fixed-Duration versus Continuous Treatment.",
    "pubdate": "2026 Mar 12",
    "epubdate": "2025 Dec 6",
    "articleids": [
        {"idtype": "pubmed", "value": "41358601"},
        {"idtype": "doi", "value": "10.1056/NEJMoa2515458"},
    ],
}


@contextmanager
def make_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Iterator[PubMedClient]:
    with httpx.Client(
        base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        yield PubMedClient(client=http_client)


@pytest.fixture(autouse=True)
def disable_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "researchlens_backend.ingestions.pubmed.PubMedClient.get_summary.retry.wait",
        wait_none(),
    )


def pubmed(
    ids: list[str], summary: object = SUMMARY
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["db"] == "pubmed"
        if request.url.path.endswith("/esearch.fcgi"):
            assert request.url.params["term"] == f"{DOI}[doi]"
            return httpx.Response(200, json={"esearchresult": {"idlist": ids}})
        assert request.url.path.endswith("/esummary.fcgi")
        assert request.url.params["id"] == ids[0]
        return httpx.Response(200, json={"result": {ids[0]: summary}})

    return handler


def test_get_summary() -> None:
    with make_client(pubmed(["41358601"])) as client:
        assert client.get_summary(f"https://doi.org/{DOI.upper()}") == SUMMARY


@pytest.mark.parametrize("ids", [[], ["1", "2"]])
def test_get_summary_needs_exactly_one_pubmed_record(ids: list[str]) -> None:
    with make_client(pubmed(ids)) as client:
        assert client.get_summary(DOI) is None


def test_get_summary_rejects_a_record_for_another_doi() -> None:
    other = {**SUMMARY, "articleids": [{"idtype": "doi", "value": "10.1056/other"}]}

    with (
        make_client(pubmed(["41358601"], other)) as client,
        pytest.raises(ValueError, match="mismatched DOI"),
    ):
        client.get_summary(DOI)


@pytest.mark.parametrize(
    "summary", [{"uid": "41358601"}, {"articleids": "none"}, "not an object"]
)
def test_get_summary_rejects_unverifiable_or_malformed_records(summary: object) -> None:
    with (
        make_client(pubmed(["41358601"], summary)) as client,
        pytest.raises(ValueError, match="PubMed"),
    ):
        client.get_summary(DOI)


@pytest.mark.parametrize(
    "body", [{}, {"esearchresult": {}}, {"esearchresult": {"idlist": [1]}}, []]
)
def test_get_summary_rejects_malformed_search_response(body: object) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    with make_client(handler) as client, pytest.raises(ValueError, match="PubMed"):
        client.get_summary(DOI)


def test_get_summary_invalid_doi_makes_no_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("An invalid DOI must not trigger an HTTP request")

    with make_client(handler) as client, pytest.raises(ValueError, match="Invalid DOI"):
        client.get_summary("not-a-doi")


def test_get_summary_retries_then_reports_server_errors() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(503)

    with make_client(handler) as client, pytest.raises(httpx.HTTPStatusError):
        client.get_summary(DOI)

    assert attempts == 3


def test_normalize_real_summaries(
    pubmed_summaries: dict[str, dict[str, Any] | None],
) -> None:
    nejm = pubmed_summaries["10.1056/nejmoa2515458"]
    jama = pubmed_summaries["10.1001/jama.2025.3833"]
    assert nejm is not None
    assert jama is not None

    # Expected values read from pubmed_evidence.json by hand.
    assert normalize_pubmed("10.1056/NEJMoa2515458", nejm) == ExternalEvidence(
        doi="10.1056/nejmoa2515458",
        source="pubmed",
        record_id="41358601",
        title="Fixed-Duration versus Continuous Treatment for Chronic "
        "Lymphocytic Leukemia",
        electronic_date=PartialDate(year=2025, month=12, day=6),
        issue_date=PartialDate(year=2026, month=3, day=12),
    )
    evidence = normalize_pubmed("10.1001/jama.2025.3833", jama)
    assert evidence.electronic_date is None
    assert evidence.issue_date == PartialDate(year=2025, month=6, day=10)
    assert evidence.title is not None
    assert evidence.title.endswith("The FAIR-HF2 DZHK05 Randomized Clinical Trial")
    assert evidence.issues == ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2025", PartialDate(year=2025)),
        ("2025 Jun", PartialDate(year=2025, month=6)),
        ("2026 Mar 12", PartialDate(year=2026, month=3, day=12)),
        ("2025 Dec 6", PartialDate(year=2025, month=12, day=6)),
    ],
)
def test_pubmed_dates_keep_their_precision(text: str, expected: PartialDate) -> None:
    evidence = normalize_pubmed(DOI, {"pubdate": text})

    assert evidence.issue_date == expected
    assert evidence.issues == ()


@pytest.mark.parametrize("value", [None, "", "  "])
def test_absent_pubmed_dates(value: object) -> None:
    evidence = normalize_pubmed(DOI, {"epubdate": value, "pubdate": value})

    assert evidence.electronic_date is None
    assert evidence.issue_date is None
    assert evidence.issues == ()


@pytest.mark.parametrize(
    "value",
    ["2025 Jan-Feb", "2025 Spring", "Spring 2025", "2025 Xyz 3", "2025 Feb 30", 2025],
)
def test_unrecognised_pubmed_dates_are_flagged_not_guessed(value: object) -> None:
    evidence = normalize_pubmed(DOI, {"pubdate": value})

    assert evidence.issue_date is None
    assert [issue.field for issue in evidence.issues] == ["pubdate"]


@pytest.mark.parametrize(
    ("raw_title", "title"),
    [
        ("A title.", "A title"),
        ("A title", "A title"),
        ("A question?", "A question?"),
        ("An unfinished thought...", "An unfinished thought..."),
        (None, None),
    ],
)
def test_pubmed_title_drops_only_the_added_full_stop(
    raw_title: str | None, title: str | None
) -> None:
    assert normalize_pubmed(DOI, {"title": raw_title}).title == title


def test_pubmed_evidence_needs_an_object_and_a_valid_doi() -> None:
    with pytest.raises(NormalizationError, match="must be a JSON object"):
        normalize_pubmed(DOI, None)
    with pytest.raises(NormalizationError, match="valid DOI"):
        normalize_pubmed("not-a-doi", {})
