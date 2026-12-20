from collections.abc import Mapping

from researchlens_backend.models import CrossrefMetadata, DataIssue, PartialDate
from researchlens_backend.normalization._values import (
    NormalizationError,
    build_partial_date,
    clean_text,
    flag,
    require_mapping,
)
from researchlens_backend.validation.identifiers import normalize_doi


def normalize_crossref(raw: object) -> CrossrefMetadata:
    """Convert one raw Crossref work (the ``message`` object) to CrossrefMetadata.

    Pure function: no I/O. Unusable optional values become None and are listed
    in ``CrossrefMetadata.issues``.

    Raises:
        NormalizationError: If ``raw`` is not an object, or its DOI is missing
            or invalid (the two cases have distinct messages).
    """
    record = require_mapping(raw, "Crossref work")
    issues: list[DataIssue] = []

    raw_doi = record.get("DOI")
    if raw_doi is None or (isinstance(raw_doi, str) and not raw_doi.strip()):
        raise NormalizationError("Crossref work has no DOI")
    doi = normalize_doi(raw_doi) if isinstance(raw_doi, str) else None
    if doi is None:
        raise NormalizationError("Crossref work has an invalid DOI")

    return CrossrefMetadata(
        doi=doi,
        raw_doi=raw_doi if isinstance(raw_doi, str) else None,
        title=_read_first_text(record, "title", issues),
        subtitle=_read_first_text(record, "subtitle", issues),
        published=_read_date(record, "published", issues),
        published_online=_read_date(record, "published-online", issues),
        published_print=_read_date(record, "published-print", issues),
        issued=_read_date(record, "issued", issues),
        created=_read_date(record, "created", issues),
        issues=tuple(issues),
    )


def _read_first_text(
    record: Mapping[str, object], key: str, issues: list[DataIssue]
) -> str | None:
    """Crossref stores titles and subtitles as lists; an empty list means none."""
    values = record.get(key)
    if values is None:
        return None
    if not isinstance(values, list):
        flag(issues, key, "expected a list of strings", values)
        return None
    if not values:
        return None
    if not isinstance(values[0], str):
        flag(issues, key, "expected a list of strings", values)
        return None
    if len(values) > 1:
        flag(issues, key, "multiple values; only the first is used", values)
    return clean_text(values[0])


def _read_date(
    record: Mapping[str, object], key: str, issues: list[DataIssue]
) -> PartialDate | None:
    """Read a Crossref date such as ``{"date-parts": [[2026, 2]]}``."""
    value = record.get(key)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        flag(issues, key, "expected an object", value)
        return None
    date_parts = value.get("date-parts")
    # Crossref writes an unknown date as [[null]].
    if date_parts is None or date_parts in ([], [[]], [[None]]):
        return None
    parts = date_parts[0] if isinstance(date_parts, list) else None
    parsed = None
    if (
        isinstance(parts, list)
        and len(parts) <= 3
        and all(isinstance(p, int) and not isinstance(p, bool) for p in parts)
    ):
        parsed = build_partial_date(*parts)
    if parsed is None:
        flag(issues, key, "not a valid date-parts value", value)
    return parsed
