import re
from collections.abc import Mapping
from functools import partial

from researchlens_backend.models import (
    Author,
    DataIssue,
    DoiStatus,
    Institution,
    PartialDate,
    Publication,
    Source,
    Topic,
)
from researchlens_backend.normalization._values import (
    NormalizationError,
    build_partial_date,
    flag,
    read_identifier,
    read_int,
    read_list,
    read_mapping,
    read_text,
    require_mapping,
)
from researchlens_backend.validation.identifiers import (
    normalize_doi,
    normalize_openalex_id,
    normalize_orcid,
    normalize_ror,
)

_ISO_DATE = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")

_work_id = partial(normalize_openalex_id, prefix="W")
_author_id = partial(normalize_openalex_id, prefix="A")
_institution_id = partial(normalize_openalex_id, prefix="I")
_topic_id = partial(normalize_openalex_id, prefix="T")
_source_id = partial(normalize_openalex_id, prefix="S")


def normalize_openalex(raw: object) -> Publication:
    """Convert one raw OpenAlex work into a canonical Publication.

    Pure function: no I/O. Unusable optional values become None and are listed
    in ``Publication.issues``.

    Raises:
        NormalizationError: If ``raw`` is not an object or has no valid work ID.
    """
    record = require_mapping(raw, "OpenAlex work")
    issues: list[DataIssue] = []

    openalex_id = read_identifier(record, "id", issues, "id", _work_id)
    if openalex_id is None:
        raise NormalizationError("OpenAlex work has no valid id")

    doi, doi_status, raw_doi = _read_doi(record.get("doi"), issues)

    return Publication(
        openalex_id=openalex_id,
        doi=doi,
        doi_status=doi_status,
        raw_doi=raw_doi,
        title=read_text(record, "display_name", issues, "display_name"),
        publication_year=read_int(
            record,
            "publication_year",
            issues,
            "publication_year",
            minimum=1,
            maximum=9999,
        ),
        publication_date=_read_date(record, issues),
        citation_count=read_int(
            record, "cited_by_count", issues, "cited_by_count", minimum=0
        ),
        publication_type=read_text(record, "type", issues, "type"),
        source=_read_source(record, issues),
        authors=_read_authors(record, issues),
        topics=_read_topics(record, issues),
        issues=tuple(issues),
    )


def _read_doi(
    value: object, issues: list[DataIssue]
) -> tuple[str | None, DoiStatus, str | None]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "missing", None
    if not isinstance(value, str):
        flag(issues, "doi", "expected a string", value)
        return None, "invalid", None
    doi = normalize_doi(value)
    if doi is None:
        flag(issues, "doi", "malformed identifier", value)
        return None, "invalid", value
    return doi, "valid", value


def _read_date(
    record: Mapping[str, object], issues: list[DataIssue]
) -> PartialDate | None:
    value = record.get("publication_date")
    if value is None:
        return None
    if not isinstance(value, str):
        flag(issues, "publication_date", "expected a string", value)
        return None
    match = _ISO_DATE.fullmatch(value.strip())
    parsed = None
    if match:
        year, month, day = (int(part) if part else None for part in match.groups())
        assert year is not None
        parsed = build_partial_date(year, month, day)
    if parsed is None:
        flag(issues, "publication_date", "not a valid ISO date", value)
    return parsed


def _read_source(
    record: Mapping[str, object], issues: list[DataIssue]
) -> Source | None:
    location = read_mapping(record, "primary_location", issues, "primary_location")
    if location is None:
        return None
    field = "primary_location.source"
    source = read_mapping(location, "source", issues, field)
    if source is None:
        # OpenAlex could not match a known source; keep the name it was given.
        name = read_text(
            location, "raw_source_name", issues, "primary_location.raw_source_name"
        )
        return Source(name=name) if name else None
    return Source(
        openalex_id=read_identifier(source, "id", issues, f"{field}.id", _source_id),
        name=read_text(source, "display_name", issues, f"{field}.display_name"),
        type=read_text(source, "type", issues, f"{field}.type"),
        issn_l=read_text(source, "issn_l", issues, f"{field}.issn_l"),
    )


def _read_authors(
    record: Mapping[str, object], issues: list[DataIssue]
) -> tuple[Author, ...]:
    authors: list[Author] = []
    entries = read_list(record, "authorships", issues, "authorships")
    for index, entry in enumerate(entries):
        field = f"authorships[{index}]"
        if not isinstance(entry, Mapping):
            flag(issues, field, "expected an object", entry)
            continue
        person = read_mapping(entry, "author", issues, f"{field}.author") or {}
        openalex_id = read_identifier(
            person, "id", issues, f"{field}.author.id", _author_id
        )
        name = read_text(
            person, "display_name", issues, f"{field}.author.display_name"
        ) or read_text(entry, "raw_author_name", issues, f"{field}.raw_author_name")
        if openalex_id is None and name is None:
            flag(issues, field, "author has neither id nor name", entry.get("author"))
            continue
        authors.append(
            Author(
                openalex_id=openalex_id,
                name=name,
                orcid=read_identifier(
                    person, "orcid", issues, f"{field}.author.orcid", normalize_orcid
                ),
                institutions=_read_institutions(entry, issues, field),
            )
        )
    return tuple(authors)


def _read_institutions(
    authorship: Mapping[str, object], issues: list[DataIssue], parent: str
) -> tuple[Institution, ...]:
    institutions: list[Institution] = []
    entries = read_list(authorship, "institutions", issues, f"{parent}.institutions")
    for index, entry in enumerate(entries):
        field = f"{parent}.institutions[{index}]"
        if not isinstance(entry, Mapping):
            flag(issues, field, "expected an object", entry)
            continue
        openalex_id = read_identifier(
            entry, "id", issues, f"{field}.id", _institution_id
        )
        if openalex_id is None:
            flag(issues, field, "institution has no valid id", entry.get("id"))
            continue
        institutions.append(
            Institution(
                openalex_id=openalex_id,
                name=read_text(entry, "display_name", issues, f"{field}.display_name"),
                ror=read_identifier(
                    entry, "ror", issues, f"{field}.ror", normalize_ror
                ),
                country_code=_read_country(entry, issues, f"{field}.country_code"),
            )
        )
    return tuple(institutions)


def normalize_openalex_institution(raw: object) -> Institution:
    """Convert an OpenAlex institution record into the canonical model.

    Raises:
        NormalizationError: If the record is not an object or has no valid ID.
    """
    record = require_mapping(raw, "OpenAlex institution")
    issues: list[DataIssue] = []
    openalex_id = read_identifier(record, "id", issues, "id", _institution_id)
    if openalex_id is None:
        raise NormalizationError("OpenAlex institution has no valid ID")
    return Institution(
        openalex_id=openalex_id,
        name=read_text(record, "display_name", issues, "display_name"),
        ror=read_identifier(record, "ror", issues, "ror", normalize_ror),
        country_code=_read_country(record, issues, "country_code"),
    )


def _read_country(
    entry: Mapping[str, object], issues: list[DataIssue], field: str
) -> str | None:
    code = read_text(entry, "country_code", issues, field)
    if code is None:
        return None
    if len(code) != 2 or not code.isascii() or not code.isalpha():
        flag(issues, field, "expected a two-letter country code", code)
        return None
    return code.upper()


def _read_topics(
    record: Mapping[str, object], issues: list[DataIssue]
) -> tuple[Topic, ...]:
    topics: list[Topic] = []
    for index, entry in enumerate(read_list(record, "topics", issues, "topics")):
        field = f"topics[{index}]"
        if not isinstance(entry, Mapping):
            flag(issues, field, "expected an object", entry)
            continue
        openalex_id = read_identifier(entry, "id", issues, f"{field}.id", _topic_id)
        if openalex_id is None:
            flag(issues, field, "topic has no valid id", entry.get("id"))
            continue
        topics.append(
            Topic(
                openalex_id=openalex_id,
                name=read_text(entry, "display_name", issues, f"{field}.display_name"),
                score=_read_score(entry, issues, f"{field}.score"),
                subfield=_read_level(entry, "subfield", issues, field),
                field=_read_level(entry, "field", issues, field),
                domain=_read_level(entry, "domain", issues, field),
            )
        )
    return tuple(topics)


def _read_score(
    entry: Mapping[str, object], issues: list[DataIssue], field: str
) -> float | None:
    value = entry.get("score")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        flag(issues, field, "expected a number", value)
        return None
    if not 0 <= value <= 1:
        flag(issues, field, "score outside 0..1", value)
        return None
    return float(value)


def _read_level(
    entry: Mapping[str, object], key: str, issues: list[DataIssue], parent: str
) -> str | None:
    level = read_mapping(entry, key, issues, f"{parent}.{key}")
    if level is None:
        return None
    return read_text(level, "display_name", issues, f"{parent}.{key}.display_name")
