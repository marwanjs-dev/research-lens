"""Shared helpers for turning models into MongoDB documents and back."""

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

type Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Current UTC time at the millisecond precision MongoDB stores."""
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def dump(model: BaseModel, *, exclude: set[str] | None = None) -> dict[str, Any]:
    """Model to plain JSON types. Unknown values stay as explicit nulls."""
    return model.model_dump(mode="json", exclude=exclude)


def load[ModelT: BaseModel](model: type[ModelT], document: Mapping[str, Any]) -> ModelT:
    """Rebuild a strict model from a stored sub-document.

    Validation goes through JSON so the strict models accept arrays for their
    tuple fields while still rejecting values of the wrong type.
    """
    return model.model_validate_json(json.dumps(document))
