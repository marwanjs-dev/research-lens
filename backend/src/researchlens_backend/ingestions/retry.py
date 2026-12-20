"""Bounded retries for the external scholarly APIs.

A request is repeated only for failures that may pass on their own: HTTP 429
and 5xx, timeouts and network errors. Anything else (401, 403, 404, a
malformed response) fails immediately. The number of attempts comes from
``RESEARCHLENS_HTTP_MAX_ATTEMPTS``; after the last attempt the original
exception is raised unchanged.
"""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_random_exponential,
)

from researchlens_backend.core.config import settings

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
# A server may ask for a very long pause; never wait longer than this.
MAX_WAIT_SECONDS = 60.0

_exponential_backoff = wait_random_exponential(
    multiplier=1,
    max=10,
)


def is_retryable(exc: BaseException) -> bool:
    """Whether repeating the request could succeed."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in RETRYABLE_STATUS_CODES
    return isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ),
    )


def retry_wait(retry_state: RetryCallState) -> float:
    """Exponential backoff, extended to honour a Retry-After header."""
    delay = _exponential_backoff(retry_state)

    if retry_state.outcome is None:
        return delay

    exc = retry_state.outcome.exception()

    if not isinstance(exc, httpx.HTTPStatusError):
        return delay

    retry_after = exc.response.headers.get("Retry-After")

    if retry_after is None:
        return delay

    try:
        seconds = float(int(retry_after))
    except ValueError:
        try:
            retry_date = parsedate_to_datetime(retry_after)

            if retry_date.tzinfo is None:
                retry_date = retry_date.replace(tzinfo=UTC)

            seconds = (retry_date - datetime.now(UTC)).total_seconds()

        except (ValueError, TypeError, OverflowError):
            return delay

    return min(max(delay, seconds), MAX_WAIT_SECONDS)


SOURCE_RETRY = retry(
    stop=stop_after_attempt(settings.http_max_attempts),
    wait=retry_wait,
    retry=retry_if_exception(is_retryable),
    reraise=True,
)

# One policy for every source; the separate names are kept for the clients.
OPENALEX_RETRY = SOURCE_RETRY
CROSSREF_RETRY = SOURCE_RETRY
