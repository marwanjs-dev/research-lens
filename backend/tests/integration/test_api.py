"""The HTTP API against a real MongoDB, with scripted OpenAlex and Crossref.

Requests go through the real application object: routing, validation,
error handlers, services, repositories and the database. Only the two
external APIs are replaced (``FakeSources``).
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fake_sources import (
    API_KEY,
    HEIDELBERG_ID,
    SAARLAND_ID,
    FakeSources,
    crossref_record,
    institution,
    work,
)
from fastapi.testclient import TestClient
from pymongo.database import Database
from tenacity import wait_none

from researchlens_backend.api.dependencies import (
    get_analytics,
    get_database_dependency,
    get_ingestion_service,
)
from researchlens_backend.db.mongodb import Document
from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.openalex import OpenAlexClient
from researchlens_backend.main import app
from researchlens_backend.repositories import (
    IngestionRunRepository,
    InstitutionRepository,
    PublicationRepository,
)
from researchlens_backend.services.ingestion import IngestionService

pytestmark = pytest.mark.mongodb

PARTNER = "I3000000002"
INGEST = {"institution_id": SAARLAND_ID, "from_year": 2025, "limit": 5}


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(OpenAlexClient._get.retry, "wait", wait_none())
    monkeypatch.setattr(CrossrefClient.get_work.retry, "wait", wait_none())


@pytest.fixture
def api(database: Database[Document]) -> Iterator[TestClient]:
    app.dependency_overrides[get_database_dependency] = lambda: database
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def connect(database: Database[Document], sources: FakeSources) -> None:
    """Make the API's ingestion service talk to the scripted sources."""
    openalex, crossref = sources.clients()
    app.dependency_overrides[get_ingestion_service] = lambda: IngestionService(
        openalex=openalex,
        crossref=crossref,
        institutions=InstitutionRepository(database),
        publications=PublicationRepository(database),
        runs=IngestionRunRepository(database),
    )


def demo_sources() -> FakeSources:
    """Five works: three agree with Crossref, one conflicts, one has no DOI."""
    works = [
        work(1, title="Optimal transport for beginners"),
        work(2, citations=0),
        work(3),
        work(4, title="A study of rivers"),
        work(5, doi=None),
    ]
    different = {**crossref_record(works[3]), "title": ["Volcanoes of the moon"]}
    return FakeSources(works, crossref={"10.5555/work-4": different})


def error_of(response: Any, status: int, code: str) -> dict[str, Any]:  # noqa: ANN401
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    error: dict[str, Any] = body["error"]
    return error


# --- acceptance: the complete flow a frontend performs --------------------------


def test_complete_flow_from_search_to_analytics(
    api: TestClient, database: Database[Document]
) -> None:
    connect(database, demo_sources())

    # 1. Find the institution.
    search = api.get("/institutions/search", params={"q": "Saarland"})
    assert search.status_code == 200
    assert search.json()["query"] == "Saarland"
    found = {item["openalex_id"]: item for item in search.json()["items"]}
    assert found[SAARLAND_ID]["name"] == "Saarland University"
    assert api.get("/institutions").json()["total"] == 0  # searching stores nothing

    # 2. Ingest it.
    created = api.post("/ingestions", json=INGEST)
    assert created.status_code == 201
    report = created.json()
    run = report["run"]
    assert created.headers["location"] == f"/ingestions/{run['run_id']}"
    assert run["status"] == "completed"
    assert run["retrieval_stop"] == "exhausted"
    assert run["completed_at"] is not None
    assert (run["year"], run["to_year"], run["record_limit"]) == (2025, None, 5)
    assert run["counters"] == {
        "retrieved": 5,
        "normalized": 5,
        "processed": 5,
        "inserted": 5,
        "updated": 0,
        "unchanged": 0,
        "duplicates": 0,
        "invalid": 0,
        "persistence_failures": 0,
        "identity_conflicts": 0,
    }
    assert run["crossref_outcomes"] == {
        "retrieved": 4,
        "not_found": 0,
        "error": 0,
        "not_attempted": 1,
    }
    assert run["reconciliation_outcomes"]["match"] == 3
    assert run["reconciliation_outcomes"]["conflict"] == 1
    assert run["reconciliation_outcomes"]["missing"] == 1
    assert report["institution"]["openalex_id"] == SAARLAND_ID
    assert report["quality"]["records_processed"] == 5

    # 3. The run is stored and listed.
    assert api.get(f"/ingestions/{run['run_id']}").json() == run
    listed = api.get("/ingestions", params={"institution_id": SAARLAND_ID}).json()
    assert (listed["total"], listed["limit"], listed["offset"]) == (1, 20, 0)
    assert listed["items"] == [run]

    # 4. The institution is stored with its record count.
    institutions = api.get("/institutions").json()
    assert institutions["total"] == 1
    assert institutions["items"][0]["institution"] == found[SAARLAND_ID]
    assert institutions["items"][0]["work_records"] == 5
    detail = api.get(f"/institutions/{SAARLAND_ID}").json()
    assert detail["work_records"] == 5
    assert detail["ingestion_runs"] == 1
    assert detail["latest_run"]["run_id"] == run["run_id"]

    # 5. Publications: list, filters, search.
    page = api.get("/publications", params={"institution_id": SAARLAND_ID}).json()
    assert (page["total"], page["limit"], page["offset"]) == (5, 25, 0)
    assert [item["openalex_id"] for item in page["items"]] == [
        "W1",
        "W2",
        "W3",
        "W4",
        "W5",
    ]
    first = page["items"][0]
    assert first["title"] == "Optimal transport for beginners"
    assert first["doi"] == "10.5555/work-1"
    assert first["reconciliation_status"] == "match"
    assert first["institution_ids"] == [SAARLAND_ID]
    assert first["citation_count"] == 1
    assert page["items"][1]["citation_count"] == 0  # a known zero stays 0

    def ids(**params: Any) -> list[str]:  # noqa: ANN401
        response = api.get("/publications", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == len(body["items"])
        return [item["openalex_id"] for item in body["items"]]

    assert ids(status="conflict") == ["W4"]
    assert ids(status="missing") == ["W5"]
    assert ids(needs_review="true") == ["W4"]
    assert ids(search="TRANSPORT") == ["W1"]
    assert ids(search="https://doi.org/10.5555/WORK-3") == ["W3"]
    assert ids(year=2025) == ["W1", "W2", "W3", "W4", "W5"]
    assert ids(year=2024) == []
    assert ids(from_year=2020, to_year=2025, status="match") == ["W1", "W2", "W3"]
    assert ids(institution_id=HEIDELBERG_ID) == []
    assert ids(has_identity_conflict="true") == []

    # 6. One publication and its evidence.
    conflict = api.get("/publications/W4").json()
    assert conflict["publication"]["title"] == "A study of rivers"
    assert conflict["reconciliation_status"] == "conflict"
    assert conflict["needs_review"] is True
    assert conflict["crossref"]["status"] == "retrieved"
    fields = {item["field"]: item for item in conflict["fields"]}
    assert set(fields) == {"doi", "title", "publication_year"}
    assert fields["title"]["classification"] == "conflict"
    assert fields["title"]["openalex_value"] == "A study of rivers"
    assert fields["title"]["crossref_value"] == "Volcanoes of the moon"
    assert fields["publication_year"]["classification"] == "match"
    assert [item["code"] for item in conflict["quality_issues"]] == [
        "unresolved_conflict"
    ]
    assert conflict["first_run_id"] == conflict["last_run_id"] == run["run_id"]

    evidence = api.get("/publications/W4/evidence").json()
    assert evidence["openalex_id"] == "W4"
    assert [item["source"] for item in evidence["sources"]] == ["openalex", "crossref"]
    assert evidence["original_sources"] == evidence["sources"]
    assert '"Volcanoes of the moon"' in evidence["sources"][1]["raw"]
    assert evidence["reconciliation"]["status"] == "conflict"
    assert len(evidence["history"]) == 1
    without_doi = api.get("/publications/W5").json()
    assert without_doi["crossref"]["status"] == "not_attempted"
    assert [item["code"] for item in without_doi["quality_issues"]] == ["missing_doi"]

    # 7. Analytics describe the same five records.
    overview = api.get("/analytics/overview").json()
    assert overview["work_records"] == 5
    assert (overview["with_doi"], overview["without_doi"]) == (4, 1)
    assert overview["citations"] == {
        "known": 5,
        "unknown": 0,
        "total": 1 + 0 + 3 + 4 + 5,
        "mean": 13 / 5,
        "median": 3.0,
    }
    quality = api.get("/analytics/quality").json()
    assert quality["status_counts"]["conflict"] == 1
    assert quality["needs_review"] == 1

    # 8. Repeating the ingestion changes nothing and duplicates nothing.
    again = api.post("/ingestions", json=INGEST).json()["run"]
    assert again["run_id"] != run["run_id"]
    assert again["status"] == "completed"
    assert (again["counters"]["inserted"], again["counters"]["unchanged"]) == (0, 5)
    assert api.get("/publications").json()["total"] == 5
    assert api.get("/institutions").json()["total"] == 1
    runs = api.get("/ingestions").json()
    assert runs["total"] == 2
    assert [item["run_id"] for item in runs["items"]] == [
        again["run_id"],
        run["run_id"],
    ]  # newest first
    assert len(api.get("/publications/W4/evidence").json()["history"]) == 1

    # 9. A new client with new repositories (as after a restart) sees the same data.
    app.dependency_overrides.clear()
    app.dependency_overrides[get_database_dependency] = lambda: database
    restarted = TestClient(app)
    assert restarted.get("/publications").json() == api.get("/publications").json()
    assert restarted.get("/analytics/overview").json() == overview
    assert restarted.get(f"/ingestions/{run['run_id']}").json() == run


def test_ingestion_by_unambiguous_name_and_year_range(
    api: TestClient, database: Database[Document]
) -> None:
    sources = FakeSources([work(1, year=2024), work(2, year=2025)])
    connect(database, sources)

    response = api.post(
        "/ingestions",
        json={
            "institution_name": "saarland university",
            "from_year": 2024,
            "to_year": 2025,
        },
    )

    assert response.status_code == 201
    run = response.json()["run"]
    assert run["institution_id"] == SAARLAND_ID
    assert (run["year"], run["to_year"], run["record_limit"]) == (2024, 2025, 20)
    assert "publication_year:2024|2025" in sources.works_requests[0].params["filter"]


# --- pagination -------------------------------------------------------------------


def test_pages_are_disjoint_and_cover_everything(
    api: TestClient, database: Database[Document]
) -> None:
    connect(database, demo_sources())
    api.post("/ingestions", json=INGEST)

    pages = [
        api.get("/publications", params={"limit": 2, "offset": offset}).json()
        for offset in (0, 2, 4, 6)
    ]

    assert [page["total"] for page in pages] == [5, 5, 5, 5]
    assert [len(page["items"]) for page in pages] == [2, 2, 1, 0]
    assert [page["offset"] for page in pages] == [0, 2, 4, 6]
    seen = [item["openalex_id"] for page in pages for item in page["items"]]
    assert seen == ["W1", "W2", "W3", "W4", "W5"]
    runs = api.get("/ingestions", params={"limit": 1, "offset": 1}).json()
    assert (runs["total"], runs["items"]) == (1, [])


# --- ingestion failures -------------------------------------------------------------


def test_source_failure_midway_is_reported_as_partial_not_completed(
    api: TestClient, database: Database[Document]
) -> None:
    sources = FakeSources([work(number) for number in range(1, 7)], page_size=2)
    sources.openalex_replies[1] = [500, 500, 500]
    connect(database, sources)

    response = api.post("/ingestions", json={**INGEST, "limit": 6})

    assert response.status_code == 201
    run = response.json()["run"]
    assert run["status"] == "partially_completed"
    assert run["retrieval_stop"] == "source_error"
    assert run["error"] == "OpenAlex: HTTP 500"
    assert run["counters"]["processed"] == 2
    assert api.get("/publications").json()["total"] == 2
    assert API_KEY not in response.text
    assert api.get(f"/ingestions/{run['run_id']}").json()["status"] == (
        "partially_completed"
    )


def test_source_failure_before_any_record_is_a_failed_run(
    api: TestClient, database: Database[Document]
) -> None:
    sources = FakeSources([work(1)])
    sources.openalex_replies[0] = [503, 503, 503]
    connect(database, sources)

    response = api.post("/ingestions", json=INGEST)

    assert response.status_code == 201  # a run was recorded; it did not succeed
    run = response.json()["run"]
    assert run["status"] == "failed"
    assert run["counters"]["processed"] == 0
    assert api.get("/publications").json()["total"] == 0
    assert API_KEY not in response.text


def test_unknown_institution_starts_no_run(
    api: TestClient, database: Database[Document]
) -> None:
    connect(database, FakeSources([work(1)]))

    response = api.post("/ingestions", json={**INGEST, "institution_id": "I404"})

    error = error_of(response, 404, "institution_not_found")
    assert "I404" in error["message"]
    assert api.get("/ingestions").json()["total"] == 0
    assert api.get("/institutions").json()["total"] == 0


def test_ambiguous_name_returns_the_candidates_and_starts_no_run(
    api: TestClient, database: Database[Document]
) -> None:
    twins = (
        institution(HEIDELBERG_ID, "Heidelberg University"),
        institution("I2801460691", "Heidelberg University", "US"),
    )
    connect(database, FakeSources([work(1)], institutions=twins))

    response = api.post(
        "/ingestions",
        json={"institution_name": "Heidelberg University", "from_year": 2025},
    )

    error = error_of(response, 409, "ambiguous_institution")
    assert [
        (item["openalex_id"], item["country_code"]) for item in error["details"]
    ] == [
        (HEIDELBERG_ID, "DE"),
        ("I2801460691", "US"),
    ]
    assert api.get("/ingestions").json()["total"] == 0


def test_openalex_down_while_resolving_is_a_502_without_secrets(
    api: TestClient, database: Database[Document]
) -> None:
    sources = FakeSources([work(1)])
    sources.institution_replies = [500, 500, 500]
    connect(database, sources)

    response = api.post("/ingestions", json=INGEST)

    error = error_of(response, 502, "source_unavailable")
    assert error["message"] == "OpenAlex: HTTP 500"
    assert API_KEY not in response.text
    assert "api_key" not in response.text
    assert api.get("/ingestions").json()["total"] == 0


@pytest.mark.parametrize(
    ("body", "location"),
    [
        ({"from_year": 2025}, "body"),
        ({**INGEST, "institution_name": "Saarland University"}, "body"),
        ({"institution_id": SAARLAND_ID}, "body.from_year"),
        ({**INGEST, "limit": 0}, "body.limit"),
        ({**INGEST, "limit": 201}, "body.limit"),
        ({**INGEST, "from_year": 1800}, "body.from_year"),
        ({**INGEST, "from_year": "next year"}, "body.from_year"),
        ({**INGEST, "to_year": 2024}, "body"),
        ({**INGEST, "from_year": 1990, "to_year": 2025}, "body"),
        ({**INGEST, "institution_id": "W123"}, "body.institution_id"),
        ({**INGEST, "institution_id": "not an id"}, "body.institution_id"),
        ({**INGEST, "unexpected": True}, "body.unexpected"),
    ],
)
def test_invalid_ingestion_requests_start_nothing(
    api: TestClient,
    database: Database[Document],
    body: dict[str, Any],
    location: str,
) -> None:
    sources = FakeSources([work(1)])
    connect(database, sources)

    response = api.post("/ingestions", json=body)

    error = error_of(response, 422, "invalid_request")
    assert [item["location"] for item in error["details"]] == [location]
    assert sources.works_requests == []
    assert api.get("/ingestions").json()["total"] == 0


# --- not found and invalid parameters ---------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/publications/W404",
        "/publications/W404/evidence",
        f"/institutions/{SAARLAND_ID}",
        "/ingestions/" + "0" * 32,
    ],
)
def test_unknown_resources_are_404(api: TestClient, path: str) -> None:
    error = error_of(api.get(path), 404, "not_found")

    assert "is not stored" in error["message"]


@pytest.mark.parametrize(
    ("path", "location"),
    [
        ("/publications?limit=0", "query.limit"),
        ("/publications?limit=201", "query.limit"),
        ("/publications?offset=-1", "query.offset"),
        ("/publications?status=wrong", "query.status"),
        ("/publications?year=twenty", "query.year"),
        ("/publications?year=2025&from_year=2024", "query.year"),
        ("/publications?from_year=2025&to_year=2024", "query.to_year"),
        ("/publications?institution_id=W1", "query.institution_id"),
        ("/publications?search=a", "query.search"),
        ("/publications?needs_review=perhaps", "query.needs_review"),
        ("/publications/123", "path.work_id"),
        ("/publications/I123/evidence", "path.work_id"),
        ("/institutions/W1", "path.institution_id"),
        ("/institutions?limit=1000", "query.limit"),
        ("/institutions/search", "query.q"),
        ("/institutions/search?q=a", "query.q"),
        ("/ingestions/not-a-run-id", "path.run_id"),
        ("/ingestions?limit=0", "query.limit"),
        ("/analytics/overview?status=wrong", "query.status"),
        ("/analytics/trends?from_year=2025&to_year=2020", "query.to_year"),
        ("/analytics/topics?limit=101", "query.limit"),
        ("/analytics/topics?limit=0", "query.limit"),
        ("/analytics/collaboration", "query.institution_id"),
        ("/analytics/collaboration?institution_id=bad", "query.institution_id"),
        (
            "/analytics/quality?exclude_identity_conflicts=7",
            "query.exclude_identity_conflicts",
        ),
    ],
)
def test_invalid_parameters_are_422(
    api: TestClient, database: Database[Document], path: str, location: str
) -> None:
    connect(database, FakeSources([]))

    error = error_of(api.get(path), 422, "invalid_request")

    assert [item["location"] for item in error["details"]] == [location]
    assert all(item["message"] for item in error["details"])


def test_post_only_and_get_only_routes(api: TestClient) -> None:
    error_of(api.post("/publications", json={}), 405, "method_not_allowed")
    error_of(api.delete("/ingestions"), 405, "method_not_allowed")


# --- empty database -----------------------------------------------------------------


def test_empty_database_gives_empty_pages_and_null_statistics(api: TestClient) -> None:
    empty_page = {"items": [], "total": 0, "offset": 0}
    for path, limit in (
        ("/institutions", 50),
        ("/ingestions", 20),
        ("/publications", 25),
    ):
        assert api.get(path).json() == {**empty_page, "limit": limit}

    overview = api.get("/analytics/overview").json()
    assert overview["work_records"] == 0
    assert overview["citations"] == {
        "known": 0,
        "unknown": 0,
        "total": None,
        "mean": None,
        "median": None,
    }
    assert api.get("/analytics/trends").json()["years"] == []
    assert api.get("/analytics/topics").json()["topics"] == []
    collaboration = api.get(
        "/analytics/collaboration", params={"institution_id": SAARLAND_ID}
    ).json()
    assert collaboration["collaborators"] == []
    quality = api.get("/analytics/quality").json()
    assert quality["work_records"] == 0
    assert all(field["agreement_rate"] is None for field in quality["fields"])


# --- analytics endpoints return the hand-calculated golden values --------------------


def without_filters(body: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in body.items() if key != "filters"}


def strip(expected: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in expected.items() if key != "why"}


def test_golden_analytics_through_the_api(
    api: TestClient,
    golden_database: Database[Document],
    expected_analytics: dict[str, Any],
) -> None:
    def get(path: str, **params: Any) -> dict[str, Any]:  # noqa: ANN401
        response = api.get(f"/analytics/{path}", params=params)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    assert without_filters(get("overview")) == expected_analytics["all"]
    assert without_filters(get("overview", institution_id=PARTNER)) == strip(
        expected_analytics["partner"]
    )
    assert without_filters(get("overview", exclude_identity_conflicts="true")) == strip(
        expected_analytics["without_identity_conflicts"]
    )
    # The filters that were applied are echoed back.
    assert get("overview", institution_id=PARTNER, year=2024)["filters"] == {
        "institution_id": PARTNER,
        "from_year": 2024,
        "to_year": 2024,
        "status": None,
        "exclude_identity_conflicts": False,
    }
    # Institutional totals overlap: 20 + 3 records, 20 in total.
    assert get("overview", institution_id=SAARLAND_ID)["work_records"] == 20
    assert get("overview", institution_id=PARTNER)["work_records"] == 3

    assert get("trends")["years"] == expected_analytics["trends"]
    assert get("trends", year=2024)["years"] == expected_analytics["trends"][:1]

    topics = get("topics", limit=2)
    assert topics["topics"] == expected_analytics["topics"]["top"]
    assert topics["distinct_topics"] == expected_analytics["topics"]["distinct_topics"]

    collaboration = get("collaboration", institution_id=SAARLAND_ID, limit=1)
    top = collaboration["collaborators"][0]
    assert {
        key: top[key] for key in ("openalex_id", "name", "shared_work_records")
    } == expected_analytics["collaboration"]["top"]
    assert all(
        item["openalex_id"] != SAARLAND_ID
        for item in get("collaboration", institution_id=SAARLAND_ID, limit=100)[
            "collaborators"
        ]
    )

    expected = expected_analytics["quality"]
    quality = get("quality")
    assert quality["status_counts"] == expected["status_counts"]
    assert quality["needs_review"] == expected["needs_review"]
    assert quality["crossref"] == expected["crossref"]
    assert quality["identity_conflicts"] == expected["identity_conflicts"]
    assert {
        item["field"]: item["missing"] for item in quality["missing_metadata"]
    } == expected["missing_metadata"]
    assert {item["code"]: item["records"] for item in quality["issues"]} == (
        expected["issues"]
    )
    for field in quality["fields"]:
        wanted = strip(expected["fields"][field["field"]])
        actual = {
            **field["counts"],
            "compared": field["compared"],
            "agreement_rate": field["agreement_rate"],
            "unresolved_rate": field["unresolved_rate"],
        }
        assert {name: actual[name] for name in wanted} == wanted
    assert get("quality", status="explained_difference")["work_records"] == 6

    # The publication list selects the same records as the analytics.
    listed = api.get("/publications", params={"institution_id": PARTNER}).json()
    assert listed["total"] == 3
    conflicts = api.get(
        "/publications", params={"has_identity_conflict": "true"}
    ).json()
    assert [item["openalex_id"] for item in conflicts["items"]] == [
        "W1000000014",
        "W1000000015",
    ]
    assert [item["identity_conflicts"] for item in conflicts["items"]] == [1, 1]
    flagged = api.get("/publications/W1000000015").json()
    assert flagged["identity_conflicts"][0]["kind"] == "shared_doi"
    assert flagged["identity_conflicts"][0]["other_openalex_id"] == "W1000000014"


def test_evidence_keeps_the_original_and_the_latest_payloads(
    api: TestClient, database: Database[Document]
) -> None:
    sources = FakeSources([work(1, citations=10)])
    connect(database, sources)
    api.post("/ingestions", json=INGEST)
    sources.works[0] = work(1, citations=25)
    update = api.post("/ingestions", json=INGEST).json()["run"]

    evidence = api.get("/publications/W1/evidence").json()

    assert update["counters"]["updated"] == 1
    assert '"cited_by_count": 10' in evidence["original_sources"][0]["raw"]
    assert '"cited_by_count": 25' in evidence["sources"][0]["raw"]
    assert [item["citation_count"] for item in evidence["history"]] == [10, 25]
    assert api.get("/publications/W1").json()["publication"]["citation_count"] == 25


# --- unexpected failures ----------------------------------------------------------


def test_unexpected_errors_do_not_leak_details(api: TestClient) -> None:
    def broken() -> None:
        raise RuntimeError("mongodb://user:hunter2@internal-host/secret")

    app.dependency_overrides[get_analytics] = broken

    response = api.get("/analytics/overview")

    error = error_of(response, 500, "internal_error")
    assert error["message"] == "An unexpected error occurred."
    assert "hunter2" not in response.text
    assert "internal-host" not in response.text
