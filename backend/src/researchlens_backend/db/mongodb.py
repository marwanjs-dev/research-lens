"""One managed, pooled MongoDB client for the whole application.

``MongoClient`` is thread-safe and owns a connection pool, so the application
creates it once at startup, shares it, and closes it at shutdown. Creating a
client does not connect; the first operation does, which is why the
application can start while MongoDB is still unavailable and report that
through the readiness endpoint.
"""

import logging
from typing import Any

import pymongo
from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import PyMongoError

from researchlens_backend.core.config import Settings

logger = logging.getLogger(__name__)

type Document = dict[str, Any]


def create_client(config: Settings) -> MongoClient[Document]:
    """Build the shared client from validated settings.

    Datetimes are returned timezone-aware in UTC. Credentials are passed as
    separate options, never as a connection string, so no URI containing a
    password exists that could end up in a log or an error message.
    """
    password = config.mongodb_password
    return MongoClient(
        host=config.mongodb_host,
        port=config.mongodb_port,
        username=config.mongodb_username,
        password=password.get_secret_value() if password else None,
        authSource=config.mongodb_database,
        serverSelectionTimeoutMS=config.mongodb_server_selection_timeout_ms,
        connectTimeoutMS=config.mongodb_connect_timeout_ms,
        timeoutMS=config.mongodb_operation_timeout_ms,
        maxPoolSize=config.mongodb_max_pool_size,
        appname=config.service_name,
        tz_aware=True,
    )


def get_database(client: MongoClient[Document], config: Settings) -> Database[Document]:
    """Return the application database on the shared client."""
    return client[config.mongodb_database]


def check_mongodb(client: MongoClient[Document] | None) -> bool:
    """Report whether MongoDB answers a ping on the shared client.

    The ping gets its own short budget (the server selection timeout). Without
    it, a client with an operation timeout spends that whole, longer timeout
    looking for a server, and a readiness probe would hang for ten seconds
    exactly when it should say "not ready" quickly.

    Only the exception type is logged: driver messages can contain host and
    user details that do not belong in logs.
    """
    if client is None:
        return False
    try:
        with pymongo.timeout(client.options.server_selection_timeout):
            client.admin.command("ping")
    except PyMongoError as exc:
        logger.warning("mongodb_ping_failed error=%s", type(exc).__name__)
        return False
    return True
