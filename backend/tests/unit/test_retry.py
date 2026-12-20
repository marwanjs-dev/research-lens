"""The retry policy for external APIs: what is retried, how often, how long."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from tenacity import wait_none

from researchlens_backend.core.config import Settings, settings
from researchlens_backend.ingestions import retry
from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.openalex import OpenAlexClient

Handler = Callable[[httpx.Request], httpx.Response]


def status_error(code: int, headers: dict[str, str] | None = None) -> Exception:
    request = httpx.Request("GET", "https://api.example.org/works")
    response = httpx.Response(code, headers=headers, request=request)
    return httpx.HTTPStatusError("failed", request=request, response=response)


# --- classification -----------------------------------------------------------


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_temporary_statuses_are_retried(code: int) -> None:
    assert retry.is_retryable(status_error(code)) is True


@pytest.mark.parametrize("code", [400, 401, 403, 404, 410, 422, 501])
def test_permanent_statuses_are_not_retried(code: int) -> None:
    assert retry.is_retryable(status_error(code)) is False


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectTimeout("t"),
        httpx.ReadTimeout("t"),
        httpx.PoolTimeout("t"),
        httpx.ConnectError("n"),
        httpx.ReadError("n"),
        httpx.RemoteProtocolError("p"),
    ],
)
def test_timeouts_and_network_errors_are_retried(error: Exception) -> None:
    assert retry.is_retryable(error) is True


@pytest.mark.parametrize(
    "error",
    [
        ValueError("Invalid DOI"),
        KeyError("x"),
        httpx.DecodingError("d"),
        RuntimeError(),
    ],
)
def test_other_errors_are_not_retried(error: Exception) -> None:
    assert retry.is_retryable(error) is False


# --- waiting ------------------------------------------------------------------


class Outcome:
    def __init__(self, error: BaseException | None) -> None:
        self._error = error

    def exception(self) -> BaseException | None:
        return self._error


class State:
    """The part of tenacity's retry state that the wait function reads."""

    def __init__(self, error: BaseException | None, attempt: int = 1) -> None:
        self.outcome: Outcome | None = Outcome(error)
        self.attempt_number = attempt


@pytest.fixture
def backoff(monkeypatch: pytest.MonkeyPatch) -> float:
    """Replace the random backoff by a known value."""
    monkeypatch.setattr(retry, "_exponential_backoff", lambda state: 2.0)
    return 2.0


def wait_for(error: BaseException | None) -> float:
    return retry.retry_wait(State(error))  # type: ignore[arg-type]


def test_backoff_is_used_without_a_retry_after_header(backoff: float) -> None:
    assert wait_for(status_error(503)) == backoff
    assert wait_for(httpx.ReadTimeout("t")) == backoff
    state = State(None)
    state.outcome = None
    assert retry.retry_wait(state) == backoff  # type: ignore[arg-type]


def test_retry_after_seconds_extend_the_wait(backoff: float) -> None:
    assert wait_for(status_error(429, {"Retry-After": "30"})) == 30.0
    # A shorter request never shortens our own backoff.
    assert wait_for(status_error(429, {"Retry-After": "1"})) == backoff


def test_retry_after_date_is_honoured(backoff: float) -> None:
    later = datetime.now(UTC) + timedelta(seconds=40)
    header = {"Retry-After": format_datetime(later, usegmt=True)}

    assert 35 < wait_for(status_error(503, header)) <= 40


def test_retry_after_date_in_the_past_falls_back_to_backoff(backoff: float) -> None:
    earlier = datetime.now(UTC) - timedelta(hours=1)
    header = {"Retry-After": format_datetime(earlier, usegmt=True)}

    assert wait_for(status_error(503, header)) == backoff


def test_retry_after_without_timezone_is_read_as_utc(backoff: float) -> None:
    later = (datetime.now(UTC) + timedelta(seconds=40)).replace(tzinfo=None)
    header = {"Retry-After": later.strftime("%a, %d %b %Y %H:%M:%S")}

    assert 35 < wait_for(status_error(503, header)) <= 40


@pytest.mark.parametrize("value", ["soon", "", "12.5.1", "Mon, 99 Foo 2026"])
def test_unreadable_retry_after_is_ignored(backoff: float, value: str) -> None:
    assert wait_for(status_error(429, {"Retry-After": value})) == backoff


def test_wait_is_bounded_whatever_the_server_asks(backoff: float) -> None:
    assert wait_for(status_error(429, {"Retry-After": "86400"})) == 60.0
    assert retry.MAX_WAIT_SECONDS == 60.0


def test_real_backoff_is_bounded() -> None:
    for attempt in range(1, 12):
        assert 0 <= retry.retry_wait(State(status_error(503), attempt)) <= 10  # type: ignore[arg-type]


# --- behaviour through the clients ------------------------------------------------


def crossref(handler: Handler) -> CrossrefClient:
    http = httpx.Client(
        base_url="https://api.crossref.org", transport=httpx.MockTransport(handler)
    )
    return CrossrefClient(client=http)


def openalex(handler: Handler) -> OpenAlexClient:
    http = httpx.Client(
        base_url="https://api.openalex.org", transport=httpx.MockTransport(handler)
    )
    return OpenAlexClient(client=http, api_key="k")


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the pauses between attempts instead of sleeping."""
    recorded: list[float] = []
    for function in (CrossrefClient.get_work, OpenAlexClient._get):
        monkeypatch.setattr(function.retry, "sleep", recorded.append)
    return recorded


class Script:
    """Answers each request with the next scripted reply."""

    def __init__(self, *replies: Any) -> None:  # noqa: ANN401
        self.replies = list(replies)
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, tuple):
            return httpx.Response(reply[0], headers=reply[1], json={}, request=request)
        if isinstance(reply, int):
            return httpx.Response(reply, json={}, request=request)
        return httpx.Response(200, json=reply, request=request)


WORK = {"message": {"DOI": "10.5555/abc", "title": ["T"]}}


def test_attempts_are_bounded_and_the_original_error_is_raised(
    waits: list[float],
) -> None:
    script = Script(503, 503, 503, WORK)

    with pytest.raises(httpx.HTTPStatusError) as raised:
        crossref(script).get_work("10.5555/abc")

    assert raised.value.response.status_code == 503
    assert script.calls == settings.http_max_attempts == 3
    assert len(waits) == 2  # no pause after the last attempt


def test_success_after_temporary_failures(waits: list[float]) -> None:
    script = Script(httpx.ConnectTimeout("t"), 502, WORK)

    assert crossref(script).get_work("10.5555/abc") == WORK["message"]
    assert script.calls == 3


@pytest.mark.parametrize("code", [400, 401, 403])
def test_permanent_failure_is_raised_at_once(waits: list[float], code: int) -> None:
    script = Script(code, WORK)

    with pytest.raises(httpx.HTTPStatusError):
        crossref(script).get_work("10.5555/abc")

    assert script.calls == 1
    assert waits == []


def test_not_found_is_an_answer_not_a_failure(waits: list[float]) -> None:
    script = Script(404)

    assert crossref(script).get_work("10.5555/abc") is None
    assert (script.calls, waits) == (1, [])


def test_malformed_answer_is_not_retried(waits: list[float]) -> None:
    script = Script({"unexpected": True}, WORK)

    with pytest.raises(ValidationError):
        crossref(script).get_work("10.5555/abc")

    assert script.calls == 1


def test_rate_limit_pause_follows_retry_after(waits: list[float]) -> None:
    script = Script((429, {"Retry-After": "30"}), (429, {"Retry-After": "9999"}), WORK)

    crossref(script).get_work("10.5555/abc")

    assert waits == [30.0, 60.0]


def test_openalex_retries_timeouts_and_rate_limits_too(waits: list[float]) -> None:
    script = Script(
        httpx.ReadTimeout("t"), (429, {"Retry-After": "20"}), {"results": []}
    )

    assert openalex(script).search_institutions("x") == {"results": []}
    assert script.calls == 3
    assert waits[1] == 20.0


def test_openalex_authentication_failure_is_not_retried(waits: list[float]) -> None:
    script = Script(401, {"results": []})

    with pytest.raises(httpx.HTTPStatusError):
        openalex(script).search_institutions("x")

    assert script.calls == 1


def test_unknown_institution_is_none_but_other_errors_are_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(OpenAlexClient._get.retry, "wait", wait_none())

    assert openalex(Script(404)).get_institution("I1") is None
    assert openalex(Script({"id": "I1"})).get_institution("I1") == {"id": "I1"}
    script = Script(500, 500, 500)
    with pytest.raises(httpx.HTTPStatusError):
        openalex(script).get_institution("I1")
    assert script.calls == 3


@pytest.mark.parametrize("attempts", [0, 11])
def test_attempt_count_must_be_sensible(attempts: int) -> None:
    with pytest.raises(ValidationError):
        Settings(http_max_attempts=attempts)


def test_attempt_count_is_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEARCHLENS_HTTP_MAX_ATTEMPTS", "5")

    assert Settings().http_max_attempts == 5
    stop = CrossrefClient.get_work.retry.stop
    assert getattr(stop, "max_attempt_number", None) == settings.http_max_attempts
