
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx
import pytest
from pydantic import ValidationError
from tenacity import wait_none

from researchlens_backend.ingestions.crossref import CrossrefClient


@contextmanager
def make_client(
    handler: Callable[[httpx.Request], httpx.Response],
    email: str | None = None,
) -> Iterator[CrossrefClient]:
    with httpx.Client(
        base_url="https://api.crossref.org",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        yield CrossrefClient(
            client=http_client,
            email=email,
        )


@pytest.fixture(autouse=True)
def disable_retry_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "researchlens_backend.ingestions.crossref."
        "CrossrefClient.get_work.retry.wait",
        wait_none(),
    )


def test_get_work_success() -> None:
    # Arrange
    metadata = {
        "DOI": "10.1234/example",
        "title": ["Machine Learning"],
        "publisher": "Example Publisher",
        "type": "journal-article",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/works/10.1234/example"

        return httpx.Response(
            200,
            json={"message": metadata},
        )

    # Act
    with make_client(handler) as client:
        work = client.get_work("10.1234/example")

    # Assert
    assert work == metadata


def test_get_work_normalizes_doi() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/works/10.1234/example"

        return httpx.Response(
            200,
            json={
                "message": {
                    "DOI": "10.1234/example",
                },
            },
        )

    # Act
    with make_client(handler) as client:
        work = client.get_work(
            "  https://doi.org/10.1234/EXAMPLE  "
        )

    # Assert
    assert work == {"DOI": "10.1234/example"}


def test_get_work_not_found() -> None:
    # Arrange
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1

        return httpx.Response(404)

    # Act
    with make_client(handler) as client:
        work = client.get_work("10.1234/missing")

    # Assert
    assert work is None
    assert attempts == 1


def test_get_work_invalid_doi() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid DOI must not trigger an HTTP request")

    # Act & Assert
    with make_client(handler) as client:
        with pytest.raises(ValueError, match="Invalid DOI"):
            client.get_work("invalid-doi")


def test_get_work_retries_server_error() -> None:
    # Arrange
    attempts = 0

    metadata = {
        "DOI": "10.1234/example",
        "title": ["Machine Learning"],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1

        if attempts == 1:
            return httpx.Response(503)

        return httpx.Response(
            200,
            json={"message": metadata},
        )

    # Act
    with make_client(handler) as client:
        work = client.get_work("10.1234/example")

    # Assert
    assert attempts == 2
    assert work == metadata


def test_get_work_invalid_response() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": "invalid metadata",
            },
        )

    # Act & Assert
    with make_client(handler) as client:
        with pytest.raises(ValidationError):
            client.get_work("10.1234/example")


def test_get_work_mismatched_doi() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "DOI": "10.1234/different-publication",
                    "title": ["Unrelated Publication"],
                },
            },
        )

    # Act & Assert
    with make_client(handler) as client:
        with pytest.raises(
            ValueError,
            match="Crossref returned a mismatched DOI",
        ):
            client.get_work("10.1234/example")


def test_get_work_mailto() -> None:
    # Arrange
    def handler(request: httpx.Request) -> httpx.Response:
        assert (
            request.url.params["mailto"]
            == "test@example.com"
        )

        return httpx.Response(
            200,
            json={
                "message": {
                    "DOI": "10.1234/example",
                },
            },
        )

    # Act
    with make_client(
        handler,
        email="test@example.com",
    ) as client:
        work = client.get_work("10.1234/example")

    # Assert
    assert work == {"DOI": "10.1234/example"}
