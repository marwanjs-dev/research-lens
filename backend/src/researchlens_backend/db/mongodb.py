from typing import Any

from researchlens_backend.core.config import settings


def check_mongodb() -> bool:
    """Check if MongoDB is reachable and the connection is successful."""
    from pymongo import MongoClient
    from pymongo.errors import ConnectionFailure

    try:
        client: MongoClient[dict[str, Any]] = MongoClient(
            host=settings.mongodb_host,
            port=settings.mongodb_port,
            username=settings.mongodb_username,
            authSource=settings.mongodb_database,
            serverSelectionTimeoutMS=3000,
            password=settings.mongodb_password.get_secret_value()
            if settings.mongodb_password
            else None,
        )
        client.admin.command("ping")
        return True
    except ConnectionFailure:
        return False
