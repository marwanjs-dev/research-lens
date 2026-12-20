import copy
from typing import Any

import pytest

from researchlens_backend.models import (
    Author,
    Institution,
    PartialDate,
    Publication,
    Source,
    Topic,
)
from researchlens_backend.normalization import NormalizationError, normalize_openalex

MISSING = object()


def without(record: dict[str, Any], key: str, value: object) -> dict[str, Any]:
    """Set ``key`` to ``value``, or delete it when ``value`` is MISSING."""
    if value is MISSING:
        del record[key]
    else:
        record[key] = value
    return record


def issue_fields(publication: Publication) -> list[str]:
    return [issue.field for issue in publication.issues]


def test_complete_record(openalex_complete: dict[str, Any]) -> None:
    publication = normalize_openalex(openalex_complete)

    assert publication == Publication(
        openalex_id="W1000000001",
        doi="10.5555/synthetic.example-1",
        doi_status="valid",
        raw_doi="https://doi.org/10.5555/Synthetic.Example-1",
        title="Entropy-regularised Schrödinger bridges: a naïve survey",
        publication_year=2024,
        publication_date=PartialDate(year=2024, month=2, day=29),
        citation_count=0,
        publication_type="article",
        source=Source(
            openalex_id="S5000000001",
            name="Journal of Synthetic Examples",
            type="journal",
            issn_l="1234-5678",
        ),
        authors=(
            Author(
                openalex_id="A2000000001",
                name="Zoë Müller-Łukasiewicz",
                orcid="0000-0001-5109-370X",
                institutions=(
                    Institution(
                        openalex_id="I3000000001",
                        name="Universität des Saarlandes",
                        ror="01jdpyv68",
                        country_code="DE",
                    ),
                    Institution(
                        openalex_id="I3000000002", name="Institut für Beispiele"
                    ),
                ),
            ),
            Author(openalex_id="A2000000002", name="李 明"),
        ),
        topics=(
            Topic(
                openalex_id="T4000000001",
                name="Optimal Transport",
                score=0.75,
                subfield="General Mathematics",
                field="Mathematics",
                domain="Physical Sciences",
            ),
            Topic(openalex_id="T4000000002", name="Stochastic Processes", score=0.0),
        ),
        issues=(),
    )


@pytest.mark.parametrize("doi", [MISSING, None, "", "   "])
def test_missing_doi(openalex_complete: dict[str, Any], doi: object) -> None:
    publication = normalize_openalex(without(openalex_complete, "doi", doi))

    assert publication.doi is None
    assert publication.doi_status == "missing"
    assert publication.raw_doi is None
    assert publication.issues == ()
    # The publication itself survives.
    assert publication.openalex_id == "W1000000001"
    assert publication.publication_year == 2024


@pytest.mark.parametrize(
    ("doi", "raw_doi"),
    [
        ("not-a-doi", "not-a-doi"),
        ("https://doi.org/", "https://doi.org/"),
        ("10.12/too-short-prefix", "10.12/too-short-prefix"),
        (12345, None),
    ],
)
def test_invalid_doi_is_distinguished_from_missing(
    openalex_complete: dict[str, Any], doi: object, raw_doi: str | None
) -> None:
    openalex_complete["doi"] = doi

    publication = normalize_openalex(openalex_complete)

    assert publication.doi is None
    assert publication.doi_status == "invalid"
    assert publication.raw_doi == raw_doi
    assert issue_fields(publication) == ["doi"]
    assert publication.issues[0].raw_value == repr(doi)


@pytest.mark.parametrize("title", [MISSING, None, "", " \n\t "])
def test_missing_title(openalex_complete: dict[str, Any], title: object) -> None:
    publication = normalize_openalex(without(openalex_complete, "display_name", title))

    assert publication.title is None
    assert publication.issues == ()
    assert publication.doi == "10.5555/synthetic.example-1"
    assert len(publication.authors) == 2


@pytest.mark.parametrize("authorships", [MISSING, None, []])
def test_missing_authors(
    openalex_complete: dict[str, Any], authorships: object
) -> None:
    publication = normalize_openalex(
        without(openalex_complete, "authorships", authorships)
    )

    assert publication.authors == ()
    assert publication.issues == ()
    assert publication.title is not None


@pytest.mark.parametrize(
    "primary_location",
    [MISSING, None, {}, {"source": None}, {"source": None, "raw_source_name": None}],
)
def test_missing_journal(
    openalex_complete: dict[str, Any], primary_location: object
) -> None:
    publication = normalize_openalex(
        without(openalex_complete, "primary_location", primary_location)
    )

    assert publication.source is None
    assert publication.issues == ()


def test_unmatched_journal_keeps_the_raw_name(
    openalex_complete: dict[str, Any],
) -> None:
    openalex_complete["primary_location"]["source"] = None

    publication = normalize_openalex(openalex_complete)

    assert publication.source == Source(name="J. Synth. Ex.")


def test_nullable_nested_objects(openalex_complete: dict[str, Any]) -> None:
    first, second = openalex_complete["authorships"]
    first["author"] = None
    first["institutions"] = None
    second["author"]["id"] = None
    openalex_complete["topics"][0]["subfield"] = None
    openalex_complete["topics"][0]["score"] = None
    openalex_complete["primary_location"]["source"]["id"] = None

    publication = normalize_openalex(openalex_complete)

    # With no author object the credited name is all that is known.
    assert publication.authors == (
        Author(name="Z. Müller-Łukasiewicz"),
        Author(name="李 明"),
    )
    assert publication.topics[0] == Topic(
        openalex_id="T4000000001",
        name="Optimal Transport",
        field="Mathematics",
        domain="Physical Sciences",
    )
    assert publication.source == Source(
        name="Journal of Synthetic Examples", type="journal", issn_l="1234-5678"
    )
    assert publication.issues == ()


def test_all_optional_fields_null() -> None:
    record = {
        "id": "https://openalex.org/W7",
        "doi": None,
        "display_name": None,
        "publication_year": None,
        "publication_date": None,
        "type": None,
        "cited_by_count": None,
        "authorships": None,
        "topics": None,
        "primary_location": None,
    }

    assert normalize_openalex(record) == Publication(
        openalex_id="W7", doi_status="missing"
    )
    assert normalize_openalex({"id": "W7"}) == Publication(
        openalex_id="W7", doi_status="missing"
    )


def test_negative_citation_count_is_flagged_not_kept(
    openalex_complete: dict[str, Any],
) -> None:
    openalex_complete["cited_by_count"] = -1

    publication = normalize_openalex(openalex_complete)

    assert publication.citation_count is None
    assert issue_fields(publication) == ["cited_by_count"]
    assert publication.issues[0].problem == "integer out of range"
    assert publication.issues[0].raw_value == "-1"


def test_zero_citations_differs_from_unknown(
    openalex_complete: dict[str, Any],
) -> None:
    zero = normalize_openalex(copy.deepcopy(openalex_complete))
    null = normalize_openalex(
        without(copy.deepcopy(openalex_complete), "cited_by_count", None)
    )
    absent = normalize_openalex(without(openalex_complete, "cited_by_count", MISSING))

    assert zero.citation_count == 0
    assert zero.citation_count is not None
    assert null.citation_count is None
    assert absent.citation_count is None
    assert zero.issues == null.issues == absent.issues == ()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cited_by_count", "12"),
        ("cited_by_count", 3.5),
        ("cited_by_count", 3.0),
        ("cited_by_count", True),
        ("publication_year", "2024"),
        ("publication_year", 0),
        ("publication_year", 10000),
        ("publication_year", False),
        ("publication_date", "2024-13-01"),
        ("publication_date", "2024-02-30"),
        ("publication_date", "20240229"),
        ("publication_date", "February 2024"),
        ("publication_date", 20240229),
        ("display_name", ["a list"]),
        ("type", 7),
        ("primary_location", "Nature"),
        ("authorships", {"author": {}}),
        ("topics", "physics"),
    ],
)
def test_malformed_value_becomes_none_with_evidence(
    openalex_complete: dict[str, Any], key: str, value: object
) -> None:
    openalex_complete[key] = value
    model_field = {
        "cited_by_count": "citation_count",
        "display_name": "title",
        "type": "publication_type",
        "primary_location": "source",
        "authorships": "authors",
    }.get(key, key)

    publication = normalize_openalex(openalex_complete)

    assert getattr(publication, model_field) in (None, ())
    assert issue_fields(publication) == [key]
    assert publication.issues[0].raw_value == repr(value)
    # Unrelated fields are unaffected.
    assert publication.doi == "10.5555/synthetic.example-1"


@pytest.mark.parametrize(
    ("raw", "expected", "precision"),
    [
        ("2024", PartialDate(year=2024), "year"),
        ("2024-02", PartialDate(year=2024, month=2), "month"),
        ("2024-02-29", PartialDate(year=2024, month=2, day=29), "day"),
    ],
)
def test_partial_publication_dates(
    openalex_complete: dict[str, Any], raw: str, expected: PartialDate, precision: str
) -> None:
    openalex_complete["publication_date"] = raw

    publication = normalize_openalex(openalex_complete)

    assert publication.publication_date == expected
    assert publication.publication_date is not None
    assert publication.publication_date.precision == precision


@pytest.mark.parametrize("publication_date", [MISSING, None])
def test_missing_publication_date_keeps_the_year(
    openalex_complete: dict[str, Any], publication_date: object
) -> None:
    publication = normalize_openalex(
        without(openalex_complete, "publication_date", publication_date)
    )

    assert publication.publication_date is None
    assert publication.publication_year == 2024
    assert publication.issues == ()


@pytest.mark.parametrize(
    "title",
    [
        "Alzheimer\u2019s disease \u2014 a review",
        "Charité \u2013 Universitätsmedizin Berlin",
        "量子复杂性与引力",
        "تعقيد الكم",
        "Emoji \U0001f9ea and math \u2211\u03b1\u00b2",
    ],
)
def test_unicode_is_preserved_exactly(
    openalex_complete: dict[str, Any], title: str
) -> None:
    openalex_complete["display_name"] = title

    publication = normalize_openalex(openalex_complete)

    assert publication.title == title
    assert "\ufffd" not in publication.model_dump_json()
    assert title in publication.model_dump_json()


def test_unicode_is_normalized_to_composed_form(
    openalex_complete: dict[str, Any],
) -> None:
    # "o" + combining diaeresis and precomposed "ö" are the same text.
    openalex_complete["display_name"] = "Schro\u0308dinger"

    assert normalize_openalex(openalex_complete).title == "Schr\u00f6dinger"


def test_malformed_author_identifiers_do_not_drop_the_author(
    openalex_complete: dict[str, Any],
) -> None:
    author = openalex_complete["authorships"][0]["author"]
    author["orcid"] = "https://orcid.org/not-an-orcid"
    author["id"] = "https://openalex.org/W999"  # a work ID, not an author ID

    publication = normalize_openalex(openalex_complete)

    assert publication.authors[0].name == "Zoë Müller-Łukasiewicz"
    assert publication.authors[0].openalex_id is None
    assert publication.authors[0].orcid is None
    assert len(publication.authors[0].institutions) == 2
    assert issue_fields(publication) == [
        "authorships[0].author.id",
        "authorships[0].author.orcid",
    ]


def test_unusable_authorships_are_skipped_with_evidence(
    openalex_complete: dict[str, Any],
) -> None:
    openalex_complete["authorships"] = [
        "Jane Doe",
        {"author": None, "institutions": []},
        openalex_complete["authorships"][1],
    ]

    publication = normalize_openalex(openalex_complete)

    assert publication.authors == (Author(openalex_id="A2000000002", name="李 明"),)
    assert issue_fields(publication) == ["authorships[0]", "authorships[1]"]


def test_institution_affiliations(openalex_complete: dict[str, Any]) -> None:
    openalex_complete["authorships"][0]["institutions"] = [
        {"id": "https://openalex.org/I1", "display_name": "A", "country_code": "de"},
        {"id": "I2", "ror": "https://ror.org/not-a-ror", "country_code": "DEU"},
        {"id": None, "display_name": "No identifier"},
        "Just a string",
    ]

    publication = normalize_openalex(openalex_complete)

    assert publication.authors[0].institutions == (
        Institution(openalex_id="I1", name="A", country_code="DE"),
        Institution(openalex_id="I2"),
    )
    assert issue_fields(publication) == [
        "authorships[0].institutions[1].ror",
        "authorships[0].institutions[1].country_code",
        "authorships[0].institutions[2]",
        "authorships[0].institutions[3]",
    ]


def test_topics(openalex_complete: dict[str, Any]) -> None:
    openalex_complete["topics"] = [
        {"id": "https://openalex.org/T1", "display_name": "Kept", "score": 1},
        {"id": "T2", "display_name": "Bad score", "score": 1.5},
        {"id": "T3", "score": "high", "field": "Medicine"},
        {"display_name": "No identifier"},
        None,
    ]

    publication = normalize_openalex(openalex_complete)

    assert publication.topics == (
        Topic(openalex_id="T1", name="Kept", score=1.0),
        Topic(openalex_id="T2", name="Bad score"),
        Topic(openalex_id="T3"),
    )
    assert issue_fields(publication) == [
        "topics[1].score",
        "topics[2].score",
        "topics[2].field",
        "topics[3]",
        "topics[4]",
    ]


@pytest.mark.parametrize("raw", [None, [], "W123", 42, [{"id": "W1"}]])
def test_non_object_input_is_rejected(raw: object) -> None:
    with pytest.raises(NormalizationError, match="must be a JSON object"):
        normalize_openalex(raw)


@pytest.mark.parametrize(
    "work_id",
    [MISSING, None, "", "https://openalex.org/A5026755624", "W", 123, "W12 34"],
)
def test_record_without_valid_work_id_is_rejected(
    openalex_complete: dict[str, Any], work_id: object
) -> None:
    with pytest.raises(NormalizationError, match="no valid id"):
        normalize_openalex(without(openalex_complete, "id", work_id))


def test_normalization_is_deterministic_and_does_not_mutate_input(
    openalex_complete: dict[str, Any],
) -> None:
    original = copy.deepcopy(openalex_complete)

    first = normalize_openalex(openalex_complete)
    second = normalize_openalex(openalex_complete)

    assert first == second
    assert hash(first) == hash(second)
    assert first.model_dump_json() == second.model_dump_json()
    assert openalex_complete == original
