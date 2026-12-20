"""Log configuration must keep credentials out of the logs."""

import logging
from io import StringIO

import httpx
import pytest

from researchlens_backend.core.logging import RedactSecrets, configure_logging

KEY = "sk-live-0123456789"


def test_request_urls_are_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    configure_logging()
    caplog.set_level(logging.INFO)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        client.get("https://api.openalex.org/works", params={"api_key": KEY})

    assert KEY not in caplog.text
    assert logging.getLogger("httpx").getEffectiveLevel() == logging.WARNING


def test_secrets_in_any_log_line_are_redacted() -> None:
    record = logging.LogRecord(
        "any",
        logging.ERROR,
        __file__,
        1,
        "GET %s failed",
        (f"https://x.org/works?cursor=*&api_key={KEY}&mailto=a@b.de",),
        None,
    )

    assert RedactSecrets().filter(record) is True

    assert record.getMessage() == (
        "GET https://x.org/works?cursor=*&api_key=***&mailto=*** failed"
    )


def test_ordinary_log_lines_are_untouched() -> None:
    record = logging.LogRecord(
        "any", logging.INFO, __file__, 1, "stored %d records", (5,), None
    )

    RedactSecrets().filter(record)

    assert (record.msg, record.args) == ("stored %d records", (5,))


def test_configuring_twice_adds_one_filter() -> None:
    configure_logging()
    configure_logging()

    for handler in logging.getLogger().handlers:
        assert sum(isinstance(item, RedactSecrets) for item in handler.filters) <= 1


def test_configured_log_handler_redacts_an_actual_emitted_url() -> None:
    """Exercise the installed handler, not just the filter in isolation."""
    output = StringIO()
    handler = logging.StreamHandler(output)
    root = logging.getLogger()
    original_level = root.level
    root.addHandler(handler)
    try:
        configure_logging()
        root.setLevel(logging.INFO)
        logging.getLogger("researchlens.security_probe").info(
            "source failed: %s", f"https://api.openalex.org/works?api_key={KEY}"
        )
        assert "source failed:" in output.getvalue()
        assert "api_key=***" in output.getvalue()
        assert KEY not in output.getvalue()
    finally:
        root.removeHandler(handler)
        root.setLevel(original_level)
