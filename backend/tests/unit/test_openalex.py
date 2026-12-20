from collections.abc import Callable, Iterator

import httpx
import pytest
from pydantic import ValidationError
from tenacity import wait_none

from researchlens_backend.ingestions.models import OpenAlexWorksPage
from researchlens_backend.ingestions.openalex import OpenAlexClient


@pytest.fixture
def make_client() -> Iterator[
    Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient]
]:
    """Create an OpenAlex client without real network access."""
    http_clients: list[httpx.Client] = []

    def build_client(
        handler: Callable[[httpx.Request], httpx.Response],
    ) -> OpenAlexClient:
        http_client = httpx.Client(
            base_url="https://api.openalex.org",
            transport=httpx.MockTransport(handler),
        )
        http_clients.append(http_client)
        return OpenAlexClient(client=http_client, api_key="fake-api-key")

    yield build_client

    for http_client in http_clients:
        http_client.close()


@pytest.fixture(autouse=True)
def disable_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable retry delays during automated testing."""
    monkeypatch.setattr(
        "researchlens_backend.ingestions.openalex.OpenAlexClient._get.retry.wait",
        wait_none(),
    )


def test_search_institutions(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    mock_data = {
        "meta": {"count": 1},
        "results": [
            {
                "id": "https://openalex.org/I91712215",
                "display_name": "Saarland University",
                "country_code": "DE",
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/institutions"
        assert request.url.params["search"] == "Saarland University"
        assert request.url.params["api_key"] == "fake-api-key"

        return httpx.Response(200, json=mock_data)

    client = make_client(handler)

    # Act
    institutions = client.search_institutions("Saarland University")

    # Assert
    assert institutions == mock_data


def test_search_no_results(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "meta": {"count": 0},
                "results": [],
            },
        )

    client = make_client(handler)

    # Act
    institutions = client.search_institutions("Unknown University")

    # Assert
    assert institutions["meta"]["count"] == 0
    assert institutions["results"] == []


def test_get_works(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/works"
        assert request.url.params["filter"] == (
            "institutions.id:I91712215,publication_year:2022"
        )
        assert request.url.params["per_page"] == "5"
        assert request.url.params["cursor"] == "*"
        assert request.url.params["api_key"] == "fake-api-key"

        return httpx.Response(
            200,
            json={
                "meta": {
                    "count": 1,
                    "next_cursor": None,
                },
                "results": [
                    {
                        "id": "W1",
                        "display_name": "Machine Learning",
                        "publication_year": 2022,
                    }
                ],
            },
        )

    client = make_client(handler)

    # Act
    works = client.get_works(
        institution_id="I91712215",
        year=2022,
        per_page=5,
    )

    # Assert
    assert isinstance(works, OpenAlexWorksPage)
    assert works.meta.count == 1
    assert len(works.results) == 1
    assert works.results[0]["id"] == "W1"
    assert works.results[0]["publication_year"] == 2022


def test_iter_works_multiple_pages(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    requested_cursors: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params["cursor"]
        requested_cursors.append(cursor)

        if cursor == "*":
            return httpx.Response(
                200,
                json={
                    "meta": {
                        "count": 2,
                        "next_cursor": "page2",
                    },
                    "results": [{"id": "W1"}],
                },
            )

        assert cursor == "page2"
        assert len(requested_cursors) == 2

        return httpx.Response(
            200,
            json={
                "meta": {
                    "count": 2,
                    "next_cursor": None,
                },
                "results": [{"id": "W2"}],
            },
        )

    client = make_client(handler)

    # Act
    works = list(
        client.iter_works(
            institution_id="I91712215",
            year=2022,
            per_page=1,
        )
    )

    # Assert
    assert works == [{"id": "W1"}, {"id": "W2"}]
    assert requested_cursors == ["*", "page2"]


def test_iter_works_empty_results(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    requested_cursors: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_cursors.append(request.url.params["cursor"])

        return httpx.Response(
            200,
            json={
                "meta": {
                    "count": 0,
                    "next_cursor": None,
                },
                "results": [],
            },
        )

    client = make_client(handler)

    # Act
    works = list(
        client.iter_works(
            institution_id="I91712215",
            year=2022,
        )
    )

    # Assert
    assert works == []
    assert requested_cursors == ["*"]


def test_iter_works_repeated_cursor(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    requested_cursors: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params["cursor"]
        requested_cursors.append(cursor)

        # Prevent the test itself from looping indefinitely.
        assert len(requested_cursors) <= 2

        return httpx.Response(
            200,
            json={
                "meta": {
                    "count": 2,
                    "next_cursor": "page2",
                },
                "results": [{"id": "W1"}],
            },
        )

    client = make_client(handler)

    # Act and Assert
    with pytest.raises(
        RuntimeError,
        match="Repeated OpenAlex pagination cursor",
    ):
        list(
            client.iter_works(
                institution_id="I91712215",
                year=2022,
            )
        )

    assert requested_cursors == ["*", "page2"]


def test_retry_on_server_error(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1

        if attempts == 1:
            return httpx.Response(503)

        return httpx.Response(
            200,
            json={
                "meta": {"count": 0},
                "results": [],
            },
        )

    client = make_client(handler)

    # Act
    institutions = client.search_institutions("Saarland University")

    # Assert
    assert attempts == 2
    assert institutions["results"] == []


def test_no_retry_on_authentication_error(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1

        return httpx.Response(401)

    client = make_client(handler)

    # Act and Assert
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        client.search_institutions("Saarland University")

    assert exc_info.value.response.status_code == 401
    assert attempts == 1


def test_invalid_response(
    make_client: Callable[[Callable[[httpx.Request], httpx.Response]], OpenAlexClient],
) -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "meta": {
                    "count": 1,
                    "next_cursor": None,
                },
                "results": "invalid results",
            },
        )

    client = make_client(handler)

    # Act and Assert
    with pytest.raises(ValidationError):
        client.get_works(
            institution_id="I91712215",
            year=2022,
        )


def test_reuses_injected_client_without_closing_it() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"meta": {"count": 0}, "results": []},
        )

    with httpx.Client(
        base_url="https://api.openalex.org",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        client = OpenAlexClient(client=http_client, api_key="fake-api-key")

        client.search_institutions("First University")
        client.search_institutions("Second University")

        assert len(requests) == 2
        assert http_client.is_closed is False

    assert http_client.is_closed is True
