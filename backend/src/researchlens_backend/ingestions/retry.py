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

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

_exponential_backoff = wait_random_exponential(
    multiplier=1,
    max=10,
)


def _is_retryable_status_error(exc: BaseException) -> bool:
    return (
        isinstance(exc, httpx.HTTPStatusError)
        and exc.response.status_code in RETRYABLE_STATUS_CODES
    )


def _is_retryable_crossref_error(exc: BaseException) -> bool:
    return _is_retryable_status_error(exc) or isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
        ),
    )


def _retry_wait(retry_state: RetryCallState) -> float:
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

    return max(delay, seconds)


OPENALEX_RETRY = retry(
    stop=stop_after_attempt(3),
    wait=_exponential_backoff,
    retry=retry_if_exception(_is_retryable_status_error),
    reraise=True,
)

# Shared by the Crossref and PubMed clients: both may answer 429 with Retry-After.
CROSSREF_RETRY = retry(
    stop=stop_after_attempt(3),
    wait=_retry_wait,
    retry=retry_if_exception(_is_retryable_crossref_error),
    reraise=True,
)
