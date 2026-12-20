from datetime import date

import pytest
from pydantic import ValidationError

from researchlens_backend.models import (
    CrossrefMetadata,
    Institution,
    PartialDate,
    Publication,
)


@pytest.mark.parametrize(
    ("parts", "precision", "text"),
    [
        ((2026, None, None), "year", "2026"),
        ((2026, 2, None), "month", "2026-02"),
        ((2026, 3, 12), "day", "2026-03-12"),
        ((987, 1, 5), "day", "0987-01-05"),
    ],
)
def test_partial_date_keeps_its_precision(
    parts: tuple[int, int | None, int | None], precision: str, text: str
) -> None:
    year, month, day = parts

    partial = PartialDate(year=year, month=month, day=day)

    assert partial.precision == precision
    assert str(partial) == text


def test_partial_date_never_invents_an_exact_date() -> None:
    assert PartialDate(year=2026).to_date() is None
    assert PartialDate(year=2026, month=2).to_date() is None
    assert PartialDate(year=2026, month=3, day=12).to_date() == date(2026, 3, 12)


def test_partial_date_accepts_a_leap_day() -> None:
    assert PartialDate(year=2024, month=2, day=29).to_date() == date(2024, 2, 29)


@pytest.mark.parametrize(
    "parts",
    [
        {"year": 2025, "day": 3},  # a day without a month
        {"year": 2025, "month": 13},
        {"year": 2025, "month": 0},
        {"year": 2025, "month": 2, "day": 30},
        {"year": 2025, "month": 2, "day": 29},  # 2025 is not a leap year
        {"year": 0},
        {"year": 10000},
        {"year": "2025"},  # strict: strings are not coerced to numbers
        {},
    ],
)
def test_partial_date_rejects_impossible_dates(parts: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        PartialDate.model_validate(parts)


def make_publication(**overrides: object) -> Publication:
    fields: dict[str, object] = {"openalex_id": "W1", "doi_status": "missing"}
    return Publication.model_validate({**fields, **overrides})


def test_publication_needs_only_identity() -> None:
    publication = make_publication()

    assert publication.title is None
    assert publication.citation_count is None
    assert publication.publication_date is None
    assert publication.source is None
    assert publication.authors == ()
    assert publication.topics == ()
    assert publication.issues == ()


def test_publication_rejects_negative_citation_count() -> None:
    with pytest.raises(ValidationError, match="citation_count"):
        make_publication(citation_count=-1)


def test_publication_zero_citations_is_not_unknown() -> None:
    assert make_publication(citation_count=0).citation_count == 0
    assert make_publication(citation_count=None).citation_count is None
    assert make_publication(citation_count=0) != make_publication()


@pytest.mark.parametrize(
    "overrides",
    [
        {"citation_count": "5"},
        {"citation_count": 5.0},
        {"publication_year": "2025"},
        {"publication_year": 0},
        {"title": 123},
        {"authors": "nobody"},
        {"unexpected_field": 1},
        {"openalex_id": None},
    ],
)
def test_publication_rejects_wrong_types_and_unknown_fields(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        make_publication(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"doi": "10.1234/abc", "doi_status": "missing"},
        {"doi": "10.1234/abc", "doi_status": "invalid"},
        {"doi": None, "doi_status": "valid"},
        {"doi_status": "unknown"},
    ],
)
def test_publication_doi_must_agree_with_its_status(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        make_publication(**overrides)


def test_models_are_immutable_and_hashable() -> None:
    publication = make_publication(doi="10.1234/abc", doi_status="valid")

    with pytest.raises(ValidationError):
        publication.title = "changed"

    assert hash(publication) == hash(
        make_publication(doi="10.1234/abc", doi_status="valid")
    )


@pytest.mark.parametrize("country_code", ["de", "DEU", "D", "D1"])
def test_institution_rejects_malformed_country_code(country_code: str) -> None:
    with pytest.raises(ValidationError):
        Institution(openalex_id="I1", country_code=country_code)


@pytest.mark.parametrize(
    ("title", "subtitle", "full_title"),
    [
        ("Main", "Sub", "Main: Sub"),
        ("Main", None, "Main"),
        (None, "Sub", None),
        (None, None, None),
    ],
)
def test_crossref_full_title(
    title: str | None, subtitle: str | None, full_title: str | None
) -> None:
    metadata = CrossrefMetadata(doi="10.1234/abc", title=title, subtitle=subtitle)

    assert metadata.full_title == full_title
    # The parts stay separately available.
    assert metadata.title == title
    assert metadata.subtitle == subtitle


def test_crossref_years_follow_their_own_dates() -> None:
    metadata = CrossrefMetadata(
        doi="10.1234/abc",
        published=PartialDate(year=2025, month=12, day=6),
        published_online=PartialDate(year=2025, month=12, day=6),
        published_print=PartialDate(year=2026, month=3),
    )

    assert metadata.published_year == 2025
    assert metadata.published_online_year == 2025
    assert metadata.published_print_year == 2026
    assert metadata.issued_year is None
