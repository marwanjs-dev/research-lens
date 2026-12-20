"""The managed MongoDB client, tested without any server.

Port 1 on localhost refuses connections immediately, which stands in for a
database that is down.
"""

import logging
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from pymongo.errors import PyMongoError, ServerSelectionTimeoutError

from researchlens_backend import main
from researchlens_backend.core.config import Settings
from researchlens_backend.db.mongodb import check_mongodb, create_client, get_database
from researchlens_backend.models import Institution
from researchlens_backend.repositories import (
    IngestionRunRepository,
    InstitutionRepository,
    PublicationRecord,
    PublicationRepository,
    store_batch,
)

PASSWORD = "s3cret-Passw0rd"
MakeRecord = Callable[..., PublicationRecord]


@pytest.fixture
def unreachable() -> Settings:
    return Settings(
        mongodb_host="127.0.0.1",
        mongodb_port=1,
        mongodb_database="researchlens",
        mongodb_username="example_user",
        mongodb_password=SecretStr(PASSWORD),
        mongodb_server_selection_timeout_ms=300,
        mongodb_connect_timeout_ms=300,
        mongodb_operation_timeout_ms=600,
    )


def test_client_is_configured_from_settings(unreachable: Settings) -> None:
    config = unreachable.model_copy(update={"mongodb_max_pool_size": 7})

    with create_client(config) as client:  # creating a client does not connect
        options = client.options
        assert options.server_selection_timeout == 0.3
        assert options.pool_options.connect_timeout == 0.3
        assert options.timeout == 0.6
        assert options.pool_options.max_pool_size == 7
        assert options.codec_options.tz_aware is True
        assert options.pool_options.metadata["application"]["name"] == (
            "researchlens-backend"
        )
        assert get_database(client, config).name == "researchlens"


def test_timeouts_have_defaults_and_can_be_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings().mongodb_server_selection_timeout_ms == 3000
    assert Settings().mongodb_operation_timeout_ms == 10000
    assert Settings().mongodb_max_pool_size == 20

    monkeypatch.setenv("RESEARCHLENS_MONGODB_OPERATION_TIMEOUT_MS", "2500")
    assert Settings().mongodb_operation_timeout_ms == 2500


@pytest.mark.parametrize(
    "name",
    [
        "mongodb_server_selection_timeout_ms",
        "mongodb_connect_timeout_ms",
        "mongodb_operation_timeout_ms",
        "mongodb_max_pool_size",
    ],
)
@pytest.mark.parametrize("value", [0, -1])
def test_nonsensical_limits_are_rejected(name: str, value: int) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({name: value})


def test_no_client_means_not_ready() -> None:
    assert check_mongodb(None) is False


def test_unreachable_database_is_reported_without_leaking_credentials(
    unreachable: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with create_client(unreachable) as client:
        assert check_mongodb(client) is False

    assert "mongodb_ping_failed error=ServerSelectionTimeoutError" in caplog.text
    assert PASSWORD not in caplog.text
    assert "example_user" not in caplog.text
    assert PASSWORD not in repr(unreachable)


def test_readiness_answers_quickly_even_with_a_long_operation_timeout(
    unreachable: Settings,
) -> None:
    config = unreachable.model_copy(update={"mongodb_operation_timeout_ms": 30000})

    with create_client(config) as client:
        started = time.perf_counter()
        assert check_mongodb(client) is False
        elapsed = time.perf_counter() - started

    assert elapsed < 5


def test_repository_raises_when_the_database_is_unreachable(
    unreachable: Settings,
) -> None:
    with create_client(unreachable) as client:
        repository = PublicationRepository(get_database(client, unreachable))

        with pytest.raises(ServerSelectionTimeoutError):
            repository.get("W1")
        with pytest.raises(PyMongoError):
            repository.count()


def test_batch_does_not_start_when_the_database_is_unreachable(
    unreachable: Settings, make_record: MakeRecord
) -> None:
    with create_client(unreachable) as client:
        database = get_database(client, unreachable)

        with pytest.raises(PyMongoError):
            store_batch(
                [make_record()],
                institution=Institution(openalex_id="I1"),
                institutions=InstitutionRepository(database),
                publications=PublicationRepository(database),
                runs=IngestionRunRepository(database),
            )


def test_application_starts_and_reports_not_ready_without_a_database(
    unreachable: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(main, "settings", unreachable)
    caplog.set_level(logging.WARNING)

    with TestClient(main.app) as client:
        health = client.get("/health")
        ready = client.get("/ready")

    assert health.status_code == 200
    assert ready.status_code == 503
    assert ready.json() == {"status": "not ready", "service": "researchlens-backend"}
    assert "mongodb_indexes_not_ensured error=ServerSelectionTimeoutError" in (
        caplog.text
    )
    assert PASSWORD not in caplog.text
    assert PASSWORD not in ready.text


def test_database_dependency_requires_a_running_application() -> None:
    request = cast(
        Request, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    )

    with pytest.raises(RuntimeError, match="MongoDB client is not available"):
        main.get_mongo_client(request)


def test_record_must_be_consistent(make_record: MakeRecord) -> None:
    record = make_record()
    other = make_record(openalex_id="W2")

    with pytest.raises(ValidationError, match="different publication"):
        PublicationRecord(
            publication=other.publication, reconciliation=record.reconciliation
        )
    with pytest.raises(ValidationError, match="one record per source"):
        PublicationRecord(
            publication=record.publication, sources=(*record.sources, *record.sources)
        )
