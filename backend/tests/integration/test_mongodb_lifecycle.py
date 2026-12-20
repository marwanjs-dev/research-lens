"""The application's shared MongoDB client against a real server."""

import uuid

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import InvalidOperation

from researchlens_backend import main
from researchlens_backend.api import dependencies
from researchlens_backend.core.config import Settings
from researchlens_backend.db.mongodb import Document, check_mongodb, create_client

pytestmark = pytest.mark.mongodb


def test_ping_succeeds_on_a_reachable_server(
    mongo_client: MongoClient[Document],
) -> None:
    assert check_mongodb(mongo_client) is True


@pytest.mark.usefixtures("mongo_client")
def test_one_client_serves_many_operations(test_settings: Settings) -> None:
    with create_client(test_settings) as client:
        for _ in range(25):
            assert check_mongodb(client) is True

        connections = client.admin.command("serverStatus")["connections"]
        assert connections["current"] < 25


def test_lifespan_opens_one_client_ensures_indexes_and_closes_it(
    test_settings: Settings,
    mongo_client: MongoClient[Document],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = f"researchlens_test_{uuid.uuid4().hex}"
    config = test_settings.model_copy(update={"mongodb_database": name})
    monkeypatch.setattr(main, "settings", config)
    monkeypatch.setattr(dependencies, "settings", config)
    try:
        with TestClient(main.app) as client:
            shared = main.app.state.mongo_client
            assert isinstance(shared, MongoClient)

            responses = [client.get("/ready") for _ in range(3)]

            assert [response.status_code for response in responses] == [200] * 3
            assert responses[0].json() == {
                "status": "ready",
                "service": "researchlens-backend",
            }
            assert main.app.state.mongo_client is shared
            assert main.get_database_dependency(shared).name == name
            assert (
                "doi_lookup" in mongo_client[name]["publications"].index_information()
            )

        # Shutdown closed the client and released its connections.
        assert main.app.state.mongo_client is None
        with pytest.raises(InvalidOperation):
            shared.admin.command("ping")
    finally:
        assert name.startswith("researchlens_test_")
        mongo_client.drop_database(name)
