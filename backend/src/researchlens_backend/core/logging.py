"""Logging setup shared by the API process and the command line."""

import logging
import re

_SECRET_PARAMETER = re.compile(r"(api_key|mailto)=[^&\s\"']+", re.IGNORECASE)


class RedactSecrets(logging.Filter):
    """Blank out credentials that appear in request URLs.

    OpenAlex takes its API key as a query parameter, so any log line that
    contains a request URL would contain the key.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _SECRET_PARAMETER.sub(r"\1=***", message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


def configure_logging() -> None:
    """Log at INFO, without request URLs and with secrets redacted.

    httpx logs every request URL at INFO; it is limited to warnings. The
    redaction filter is a second line of defence for anything else that logs
    a URL.
    """
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(item, RedactSecrets) for item in handler.filters):
            handler.addFilter(RedactSecrets())
