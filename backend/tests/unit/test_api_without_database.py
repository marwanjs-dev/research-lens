"""API behaviour that needs no running MongoDB.

Covers an unreachable database, the legacy /works endpoint, CORS and the
OpenAPI description.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fake_sources import API_KEY, SAARLAND_ID, FakeSources, work
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient
from tenacity import wait_none

from researchlens_backend import main
from researchlens_backend.api.dependencies import (
    get_database_dependency,
    get_ingestion_service,
    get_openalex_http_client,
)
from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.openalex import OpenAlexClient
from researchlens_backend.repositories import (
    IngestionRunRepository,
    InstitutionRepository,
    PublicationRepository,
)
from researchlens_backend.services.ingestion import IngestionService

PASSWORD = "do-not-leak-this-password"


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(OpenAlexClient._get.retry, "wait", wait_none())
    monkeypatch.setattr(CrossrefClient.get_work.retry, "wait", wait_none())


@pytest.fixture
def api() -> Iterator[TestClient]:
    yield TestClient(main.app, raise_server_exceptions=False)
    main.app.dependency_overrides.clear()


def error_of(response: Any, status: int, code: str) -> dict[str, Any]:  # noqa: ANN401
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    error: dict[str, Any] = body["error"]
    return error


# --- database unavailable ----------------------------------------------------------


@pytest.fixture
def unreachable_database(api: TestClient) -> Iterator[None]:
    """Point the API at a port where no MongoDB listens."""
    client: MongoClient[dict[str, Any]] = MongoClient(
        host="127.0.0.1",
        port=1,
        username="app_user",
        password=PASSWORD,
        serverSelectionTimeoutMS=200,
        connectTimeoutMS=200,
        timeoutMS=400,
    )
    database = client["researchlens_unreachable"]
    main.app.dependency_overrides[get_database_dependency] = lambda: database
    openalex, crossref = FakeSources([work(1)]).clients()
    main.app.dependency_overrides[get_ingestion_service] = lambda: IngestionService(
        openalex=openalex,
        crossref=crossref,
        institutions=InstitutionRepository(database),
        publications=PublicationRepository(database),
        runs=IngestionRunRepository(database),
    )
    yield
    client.close()


@pytest.mark.parametrize(
    "path",
    [
        "/institutions",
        f"/institutions/{SAARLAND_ID}",
        "/ingestions",
        "/ingestions/" + "0" * 32,
        "/publications",
        "/publications/W1",
        "/publications/W1/evidence",
        "/analytics/overview",
        "/analytics/trends",
        "/analytics/topics",
        f"/analytics/collaboration?institution_id={SAARLAND_ID}",
        "/analytics/quality",
    ],
)
@pytest.mark.usefixtures("unreachable_database")
def test_database_unavailable_is_a_503_without_connection_details(
    api: TestClient, path: str
) -> None:
    response = api.get(path)

    error = error_of(response, 503, "database_unavailable")
    assert error["message"] == "The database is not available. Try again."
    assert error["details"] == []
    for secret in (PASSWORD, "app_user", "127.0.0.1", "mongodb://"):
        assert secret not in response.text


@pytest.mark.usefixtures("unreachable_database")
def test_ingestion_without_a_database_is_a_503_not_a_completed_run(
    api: TestClient,
) -> None:
    response = api.post(
        "/ingestions",
        json={"institution_id": SAARLAND_ID, "from_year": 2025, "limit": 1},
    )

    error_of(response, 503, "database_unavailable")
    assert "completed" not in response.text
    assert PASSWORD not in response.text


@pytest.mark.usefixtures("unreachable_database")
def test_search_needs_no_database(api: TestClient) -> None:
    response = api.get("/institutions/search", params={"q": "Saarland"})

    assert response.status_code == 200
    assert response.json()["items"][0]["openalex_id"] == SAARLAND_ID


def test_requests_before_startup_are_a_503(api: TestClient) -> None:
    # No lifespan has run for this client, so no shared connections exist.
    error = error_of(api.get("/publications"), 503, "service_not_ready")

    assert error["message"] == "MongoDB client is not available"


@pytest.mark.usefixtures("unreachable_database")
def test_invalid_requests_are_rejected_without_touching_the_database(
    api: TestClient,
) -> None:
    error_of(api.get("/publications?limit=0"), 422, "invalid_request")


# --- legacy /works ------------------------------------------------------------------


@pytest.fixture
def works_api(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> FakeSources:
    sources = FakeSources([work(1), work(2), work(3)], page_size=2)
    openalex, _ = sources.clients()
    main.app.dependency_overrides[get_openalex_http_client] = lambda: openalex._client
    monkeypatch.setattr(
        main,
        "settings",
        main.settings.model_copy(update={"openalex_api_key": SecretStr(API_KEY)}),
    )
    return sources


def test_works_passes_a_page_through(api: TestClient, works_api: FakeSources) -> None:
    response = api.get("/works", params={"institution_id": SAARLAND_ID, "year": 2025})

    assert response.status_code == 200
    body = response.json()
    assert body["meta"]["count"] == 3
    assert [item["id"] for item in body["results"]] == [
        "https://openalex.org/W1",
        "https://openalex.org/W2",
    ]
    request = works_api.works_requests[0]
    assert request.params["per_page"] == "10"
    assert SAARLAND_ID in request.params["filter"]
    assert API_KEY not in response.text


def test_works_reports_an_upstream_failure_without_the_key(
    api: TestClient, works_api: FakeSources
) -> None:
    works_api.openalex_replies[0] = [500, 500, 500]

    response = api.get("/works", params={"institution_id": SAARLAND_ID, "year": 2025})

    error = error_of(response, 502, "source_unavailable")
    assert error["message"] == "OpenAlex: HTTP 500"
    assert API_KEY not in response.text


@pytest.mark.parametrize(
    "query",
    [
        "year=2025",
        f"institution_id={SAARLAND_ID}",
        f"institution_id={SAARLAND_ID}&year=soon",
        f"institution_id={SAARLAND_ID}&year=2025&per_page=0",
        f"institution_id={SAARLAND_ID}&year=2025&per_page=201",
    ],
)
@pytest.mark.usefixtures("works_api")
def test_works_validates_its_parameters(api: TestClient, query: str) -> None:
    error_of(api.get(f"/works?{query}"), 422, "invalid_request")


def test_works_without_an_api_key_is_a_503(
    api: TestClient, works_api: FakeSources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        main, "settings", main.settings.model_copy(update={"openalex_api_key": None})
    )

    response = api.get("/works", params={"institution_id": SAARLAND_ID, "year": 2025})

    error_of(response, 503, "source_not_configured")
    assert works_api.works_requests == []


# --- CORS and OpenAPI -----------------------------------------------------------------


def test_cors_allows_configured_origins_only(api: TestClient) -> None:
    allowed = api.get("/health", headers={"Origin": "http://localhost:5173"})
    other = api.get("/health", headers={"Origin": "https://example.org"})
    preflight = api.options(
        "/ingestions",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in other.headers
    assert preflight.status_code == 200
    assert "POST" in preflight.headers["access-control-allow-methods"]
    assert "DELETE" not in preflight.headers["access-control-allow-methods"]


def test_openapi_describes_every_route_and_the_error_format(api: TestClient) -> None:
    schema = api.get("/openapi.json").json()

    assert sorted(schema["paths"]) == [
        "/analytics/collaboration",
        "/analytics/overview",
        "/analytics/quality",
        "/analytics/topics",
        "/analytics/trends",
        "/health",
        "/ingestions",
        "/ingestions/{run_id}",
        "/institutions",
        "/institutions/search",
        "/institutions/{institution_id}",
        "/publications",
        "/publications/{work_id}",
        "/publications/{work_id}/evidence",
        "/ready",
        "/works",
    ]
    assert set(schema["paths"]["/ingestions"]) == {"get", "post"}
    created = schema["paths"]["/ingestions"]["post"]["responses"]
    assert set(created) == {"201", "404", "409", "422", "502", "503"}
    assert created["201"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/IngestionReport"
    )
    for path, operations in schema["paths"].items():
        if path in ("/health", "/ready", "/works"):
            continue
        for operation in operations.values():
            invalid = operation["responses"]["422"]["content"]["application/json"]
            assert invalid["schema"]["$ref"].endswith("/ErrorResponse"), path
            ok = operation["responses"].get("200") or operation["responses"]["201"]
            assert "$ref" in ok["content"]["application/json"]["schema"], path
    listing = schema["paths"]["/publications"]["get"]
    parameters = {item["name"]: item for item in listing["parameters"]}
    assert set(parameters) == {
        "institution_id",
        "year",
        "from_year",
        "to_year",
        "status",
        "needs_review",
        "has_identity_conflict",
        "search",
        "limit",
        "offset",
    }
    assert parameters["limit"]["schema"]["maximum"] == 200
    assert "securitySchemes" not in schema.get("components", {})
