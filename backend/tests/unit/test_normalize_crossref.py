import copy
from typing import Any

import pytest

from researchlens_backend.models import CrossrefMetadata, PartialDate
from researchlens_backend.normalization import NormalizationError, normalize_crossref

MISSING = object()

DATE_FIELDS = [
    ("published", "published"),
    ("published-online", "published_online"),
    ("published-print", "published_print"),
    ("issued", "issued"),
]


def without(record: dict[str, Any], key: str, value: object) -> dict[str, Any]:
    """Set ``key`` to ``value``, or delete it when ``value`` is MISSING."""
    if value is MISSING:
        del record[key]
    else:
        record[key] = value
    return record


def test_complete_record(crossref_complete: dict[str, Any]) -> None:
    metadata = normalize_crossref(crossref_complete)

    assert metadata == CrossrefMetadata(
        doi="10.5555/synthetic.example-1",
        raw_doi="10.5555/Synthetic.Example-1",
        title="Entropy-regularised Schrödinger bridges",
        subtitle="A naïve survey",
        published=PartialDate(year=2023, month=12, day=20),
        published_online=PartialDate(year=2023, month=12, day=20),
        published_print=PartialDate(year=2024, month=2),
        issued=PartialDate(year=2023),
        issues=(),
    )
    assert metadata.full_title == (
        "Entropy-regularised Schrödinger bridges: A naïve survey"
    )


def test_date_semantics_are_kept_apart(crossref_complete: dict[str, Any]) -> None:
    metadata = normalize_crossref(crossref_complete)

    # Online in 2023, in print in 2024: neither year is "the" year.
    assert metadata.published_online_year == 2023
    assert metadata.published_print_year == 2024
    assert metadata.published_year == 2023
    assert metadata.issued_year == 2023


@pytest.mark.parametrize(("key", "attribute"), DATE_FIELDS)
def test_each_date_field_is_read_from_its_own_key(key: str, attribute: str) -> None:
    record = {"DOI": "10.5555/x", key: {"date-parts": [[1999, 7]]}}

    metadata = normalize_crossref(record)

    for _, other in DATE_FIELDS:
        expected = PartialDate(year=1999, month=7) if other == attribute else None
        assert getattr(metadata, other) == expected


@pytest.mark.parametrize("subtitle", [MISSING, None, []])
def test_missing_subtitle(crossref_complete: dict[str, Any], subtitle: object) -> None:
    metadata = normalize_crossref(without(crossref_complete, "subtitle", subtitle))

    assert metadata.subtitle is None
    assert metadata.title == "Entropy-regularised Schrödinger bridges"
    assert metadata.full_title == "Entropy-regularised Schrödinger bridges"
    assert metadata.issues == ()


@pytest.mark.parametrize("title", [MISSING, None, [], [""], ["  "]])
def test_missing_title(crossref_complete: dict[str, Any], title: object) -> None:
    metadata = normalize_crossref(without(crossref_complete, "title", title))

    assert metadata.title is None
    assert metadata.full_title is None
    # The subtitle is still retained on its own.
    assert metadata.subtitle == "A naïve survey"
    assert metadata.issues == ()
    assert metadata.published_year == 2023


@pytest.mark.parametrize("key", ["title", "subtitle"])
@pytest.mark.parametrize("value", ["A bare string", [42], {"text": "x"}, 7])
def test_malformed_title_values(
    crossref_complete: dict[str, Any], key: str, value: object
) -> None:
    crossref_complete[key] = value

    metadata = normalize_crossref(crossref_complete)

    assert getattr(metadata, key) is None
    assert [issue.field for issue in metadata.issues] == [key]
    assert metadata.issues[0].raw_value == repr(value)


def test_additional_titles_are_reported(crossref_complete: dict[str, Any]) -> None:
    crossref_complete["title"] = ["First title", "Second title"]

    metadata = normalize_crossref(crossref_complete)

    assert metadata.title == "First title"
    assert [(issue.field, issue.problem) for issue in metadata.issues] == [
        ("title", "multiple values; only the first is used")
    ]


@pytest.mark.parametrize(
    ("date_parts", "expected", "precision"),
    [
        ([[2026]], PartialDate(year=2026), "year"),
        ([[2026, 2]], PartialDate(year=2026, month=2), "month"),
        ([[2026, 3, 12]], PartialDate(year=2026, month=3, day=12), "day"),
    ],
)
def test_partial_dates_keep_their_precision(
    crossref_complete: dict[str, Any],
    date_parts: list[list[int]],
    expected: PartialDate,
    precision: str,
) -> None:
    crossref_complete["published-print"] = {"date-parts": date_parts}

    metadata = normalize_crossref(crossref_complete)

    assert metadata.published_print == expected
    assert metadata.published_print is not None
    assert metadata.published_print.precision == precision
    assert (metadata.published_print.to_date() is None) == (precision != "day")


@pytest.mark.parametrize(
    "value",
    [
        MISSING,
        None,
        {},
        {"date-parts": None},
        {"date-parts": []},
        {"date-parts": [[]]},
        {"date-parts": [[None]]},
    ],
)
def test_missing_dates(crossref_complete: dict[str, Any], value: object) -> None:
    for key, _ in DATE_FIELDS:
        without(crossref_complete, key, value)

    metadata = normalize_crossref(crossref_complete)

    assert metadata.published is None
    assert metadata.published_online is None
    assert metadata.published_print is None
    assert metadata.issued is None
    assert metadata.published_year is None
    assert metadata.issues == ()
    assert metadata.title == "Entropy-regularised Schrödinger bridges"


@pytest.mark.parametrize(
    "value",
    [
        {"date-parts": [[2026, 13]]},
        {"date-parts": [[2026, 2, 30]]},
        {"date-parts": [[2026, 2, 1, 5]]},
        {"date-parts": [[0]]},
        {"date-parts": [["2026"]]},
        {"date-parts": [[2026.0]]},
        {"date-parts": [[True]]},
        {"date-parts": [[None, 5]]},
        {"date-parts": [2026, 2]},
        {"date-parts": "2026-02"},
        "2026-02-01",
        [[2026, 2]],
        2026,
    ],
)
def test_malformed_dates_become_none_with_evidence(
    crossref_complete: dict[str, Any], value: object
) -> None:
    crossref_complete["published-print"] = value

    metadata = normalize_crossref(crossref_complete)

    assert metadata.published_print is None
    assert [issue.field for issue in metadata.issues] == ["published-print"]
    assert metadata.issues[0].raw_value == repr(value)
    # The other dates are unaffected.
    assert metadata.published_online == PartialDate(year=2023, month=12, day=20)


@pytest.mark.parametrize(
    ("raw_doi", "expected"),
    [
        ("10.5555/Synthetic.Example-1", "10.5555/synthetic.example-1"),
        ("https://doi.org/10.5555/ABC", "10.5555/abc"),
        ("  10.5555/abc ", "10.5555/abc"),
    ],
)
def test_doi_is_normalized(raw_doi: str, expected: str) -> None:
    assert normalize_crossref({"DOI": raw_doi}) == CrossrefMetadata(
        doi=expected, raw_doi=raw_doi
    )


@pytest.mark.parametrize("doi", [MISSING, None, "", "  "])
def test_missing_doi_is_rejected(
    crossref_complete: dict[str, Any], doi: object
) -> None:
    with pytest.raises(NormalizationError, match="has no DOI"):
        normalize_crossref(without(crossref_complete, "DOI", doi))


@pytest.mark.parametrize("doi", ["not-a-doi", "10.12/short", 105555, ["10.5555/abc"]])
def test_invalid_doi_is_rejected_differently_from_missing(
    crossref_complete: dict[str, Any], doi: object
) -> None:
    crossref_complete["DOI"] = doi

    with pytest.raises(NormalizationError, match="has an invalid DOI"):
        normalize_crossref(crossref_complete)


@pytest.mark.parametrize("raw", [None, [], "10.5555/abc", 42])
def test_non_object_input_is_rejected(raw: object) -> None:
    with pytest.raises(NormalizationError, match="must be a JSON object"):
        normalize_crossref(raw)


@pytest.mark.parametrize(
    "text",
    [
        "Alzheimer\u2019s disease \u2014 a review",
        "Über die Quantenkomplexität",
        "量子复杂性",
    ],
)
def test_unicode_is_preserved_exactly(
    crossref_complete: dict[str, Any], text: str
) -> None:
    crossref_complete["title"] = [text]
    crossref_complete["subtitle"] = [text]

    metadata = normalize_crossref(crossref_complete)

    assert metadata.title == text
    assert metadata.subtitle == text
    assert "\ufffd" not in metadata.model_dump_json()


def test_whitespace_in_titles_is_collapsed(crossref_complete: dict[str, Any]) -> None:
    crossref_complete["title"] = ["  A title\n      split over   lines "]

    assert normalize_crossref(crossref_complete).title == "A title split over lines"


def test_normalization_is_deterministic_and_does_not_mutate_input(
    crossref_complete: dict[str, Any],
) -> None:
    original = copy.deepcopy(crossref_complete)

    first = normalize_crossref(crossref_complete)
    second = normalize_crossref(crossref_complete)

    assert first == second
    assert hash(first) == hash(second)
    assert crossref_complete == original


def test_doi_registration_date_is_kept_apart_from_publication_dates() -> None:
    record = {
        "DOI": "10.5555/abc",
        "created": {
            "date-parts": [[2025, 12, 6]],
            "date-time": "2025-12-06T13:30:07Z",
            "timestamp": 1765027807000,
        },
        "published-print": {"date-parts": [[2026, 3, 12]]},
    }

    metadata = normalize_crossref(record)

    assert metadata.created == PartialDate(year=2025, month=12, day=6)
    assert metadata.published_print == PartialDate(year=2026, month=3, day=12)
    assert metadata.published is None
    assert metadata.published_year is None
