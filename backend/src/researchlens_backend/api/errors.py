"""One error format for every failure the API can report.

    {"error": {"code": "not_found", "message": "...", "details": [...]}}

Messages are written here or come from the service layer's own safe
descriptions. Driver and HTTP-client exception texts are never forwarded:
they can contain connection strings and request URLs with the API key.
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pymongo.errors import PyMongoError
from starlette.exceptions import HTTPException as StarletteHTTPException

from researchlens_backend.services.ingestion import (
    AmbiguousInstitutionError,
    InstitutionNotFoundError,
    SourceUnavailableError,
)

logger = logging.getLogger(__name__)


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[dict[str, Any]] = []


class ErrorResponse(BaseModel):
    """The body of every non-2xx response."""

    error: ErrorBody


class ApiError(Exception):
    """A failure with a deliberate status code and a message safe to show."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or []


class ServiceNotReadyError(RuntimeError):
    """A shared connection is missing, e.g. the application has not started."""


def not_found(what: str, identifier: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} {identifier} is not stored")


def invalid(message: str, location: str) -> ApiError:
    return ApiError(
        422,
        "invalid_request",
        "The request is not valid.",
        [{"location": location, "message": message}],
    )


def _respond(
    status_code: int,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, details=details or [])
    )
    return JSONResponse(status_code=status_code, content=body.model_dump())


_HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}

# Documented on every business route.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorResponse, "description": "Invalid request"},
    503: {"model": ErrorResponse, "description": "Database unavailable"},
}
NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse, "description": "Not stored"},
}
SOURCE_ERRORS: dict[int | str, dict[str, Any]] = {
    502: {"model": ErrorResponse, "description": "OpenAlex did not answer usably"},
}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _respond(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "location": ".".join(str(part) for part in error["loc"]),
                "message": error["msg"],
            }
            for error in exc.errors()
        ]
        return _respond(422, "invalid_request", "The request is not valid.", details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        return _respond(exc.status_code, code, str(exc.detail))

    @app.exception_handler(InstitutionNotFoundError)
    async def unknown_institution(
        _: Request, exc: InstitutionNotFoundError
    ) -> JSONResponse:
        return _respond(404, "institution_not_found", str(exc))

    @app.exception_handler(AmbiguousInstitutionError)
    async def ambiguous_institution(
        _: Request, exc: AmbiguousInstitutionError
    ) -> JSONResponse:
        candidates = [item.model_dump() for item in exc.candidates]
        return _respond(
            409,
            "ambiguous_institution",
            f"{exc}. Choose one and send its institution_id.",
            candidates,
        )

    @app.exception_handler(SourceUnavailableError)
    async def source_unavailable(
        _: Request, exc: SourceUnavailableError
    ) -> JSONResponse:
        # The service builds this text with describe(): a status code or an
        # error class name, never a URL.
        return _respond(502, "source_unavailable", str(exc))

    @app.exception_handler(PyMongoError)
    async def database_unavailable(request: Request, exc: PyMongoError) -> JSONResponse:
        logger.error(
            "database_unavailable path=%s error=%s",
            request.url.path,
            type(exc).__name__,
        )
        return _respond(
            503, "database_unavailable", "The database is not available. Try again."
        )

    @app.exception_handler(ServiceNotReadyError)
    async def not_ready(_: Request, exc: ServiceNotReadyError) -> JSONResponse:
        return _respond(503, "service_not_ready", str(exc))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unexpected_error path=%s error=%s", request.url.path, type(exc).__name__
        )
        return _respond(500, "internal_error", "An unexpected error occurred.")
