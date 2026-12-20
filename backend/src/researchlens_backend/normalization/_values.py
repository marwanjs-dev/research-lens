"""Readers that turn untrusted JSON values into typed values.

Every reader follows one rule: an absent value becomes None, and a value that
is present but unusable becomes None *and* is recorded as a DataIssue. Nothing
is coerced into a value the source did not state.
"""

import unicodedata
from collections.abc import Callable, Mapping, Sequence

from researchlens_backend.models import DataIssue, PartialDate


class NormalizationError(ValueError):
    """The record cannot be normalized at all (not an object, or no identity)."""


def flag(issues: list[DataIssue], field: str, problem: str, value: object) -> None:
    issues.append(DataIssue(field=field, problem=problem, raw_value=repr(value)[:200]))


def require_mapping(raw: object, what: str) -> Mapping[str, object]:
    if not isinstance(raw, Mapping):
        raise NormalizationError(f"{what} must be a JSON object")
    return raw


def clean_text(value: str) -> str | None:
    """Collapse whitespace and apply NFC; characters themselves are preserved."""
    text = " ".join(unicodedata.normalize("NFC", value).split())
    return text or None


def read_text(
    raw: Mapping[str, object], key: str, issues: list[DataIssue], field: str
) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        flag(issues, field, "expected a string", value)
        return None
    return clean_text(value)


def read_int(
    raw: Mapping[str, object],
    key: str,
    issues: list[DataIssue],
    field: str,
    *,
    minimum: int,
    maximum: int | None = None,
) -> int | None:
    value = raw.get(key)
    if value is None:
        return None
    # bool is a subclass of int; True must not become the number 1.
    if isinstance(value, bool) or not isinstance(value, int):
        flag(issues, field, "expected an integer", value)
        return None
    if value < minimum or (maximum is not None and value > maximum):
        flag(issues, field, "integer out of range", value)
        return None
    return value


def read_identifier(
    raw: Mapping[str, object],
    key: str,
    issues: list[DataIssue],
    field: str,
    parse: Callable[[str], str | None],
) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        flag(issues, field, "expected a string", value)
        return None
    if not value.strip():
        return None
    identifier = parse(value)
    if identifier is None:
        flag(issues, field, "malformed identifier", value)
    return identifier


def read_mapping(
    raw: Mapping[str, object], key: str, issues: list[DataIssue], field: str
) -> Mapping[str, object] | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        flag(issues, field, "expected an object", value)
        return None
    return value


def read_list(
    raw: Mapping[str, object], key: str, issues: list[DataIssue], field: str
) -> Sequence[object]:
    value = raw.get(key)
    if value is None:
        return ()
    if not isinstance(value, list):
        flag(issues, field, "expected a list", value)
        return ()
    return value


def build_partial_date(
    year: int, month: int | None = None, day: int | None = None
) -> PartialDate | None:
    """Return a PartialDate, or None if the parts are not a possible date."""
    try:
        return PartialDate(year=year, month=month, day=day)
    except ValueError:
        return None
