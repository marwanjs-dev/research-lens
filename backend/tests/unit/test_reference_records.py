"""Real API records checked against hand-curated expectations.

Expected values come from tests/fixtures/real/expected_outcomes.json, which
was written by reading the raw records, not by running the code under test.
"""

from collections.abc import Callable
from typing import Any

import pytest

from researchlens_backend.normalization import normalize_crossref, normalize_openalex

RecordLoader = Callable[[str, str], dict[str, Any]]

DOIS = [
    "10.1016/j.physrep.2025.11.001",
    "10.1056/nejmoa2515458",
    "10.1001/jama.2025.3833",
    "10.1016/j.jacc.2025.07.049",
    "10.1038/s41746-025-01583-5",
]


def test_every_curated_record_is_tested(expected_outcomes: dict[str, Any]) -> None:
    assert sorted(expected_outcomes) == sorted(DOIS)


@pytest.mark.parametrize("doi", DOIS)
def test_openalex_reference_record(
    doi: str, real_record: RecordLoader, expected_outcomes: dict[str, Any]
) -> None:
    expected = expected_outcomes[doi]["openalex"]

    publication = normalize_openalex(real_record("openalex", doi))

    assert publication.doi == doi
    assert publication.doi_status == "valid"
    assert publication.raw_doi == f"https://doi.org/{doi}"
    assert publication.openalex_id == expected["openalex_id"]
    assert publication.title == expected["title"]
    assert publication.publication_year == expected["publication_year"]
    assert str(publication.publication_date) == expected["publication_date"]
    assert publication.publication_type == expected["publication_type"]
    assert publication.citation_count == expected["citation_count"]
    assert len(publication.authors) == expected["author_count"]
    assert publication.source is not None
    assert publication.source.openalex_id == expected["source_id"]
    assert publication.source.name == expected["source_name"]
    assert [topic.openalex_id for topic in publication.topics] == expected["topic_ids"]

    first_author = publication.authors[0]
    assert first_author.openalex_id == expected["first_author"]["openalex_id"]
    assert first_author.name == expected["first_author"]["name"]
    assert first_author.orcid == expected["first_author"]["orcid"]
    assert [
        institution.openalex_id for institution in first_author.institutions
    ] == expected["first_author"]["institution_ids"]

    # Real, well-formed records must not trigger data-quality issues.
    assert publication.issues == ()


@pytest.mark.parametrize("doi", DOIS)
def test_crossref_reference_record(
    doi: str, real_record: RecordLoader, expected_outcomes: dict[str, Any]
) -> None:
    expected = expected_outcomes[doi]["crossref"]

    metadata = normalize_crossref(real_record("crossref", doi))

    def text(value: object) -> str | None:
        return None if value is None else str(value)

    assert metadata.doi == doi
    assert metadata.title == expected["title"]
    assert metadata.subtitle == expected["subtitle"]
    assert text(metadata.published) == expected["published"]
    assert text(metadata.published_online) == expected["published_online"]
    assert text(metadata.published_print) == expected["published_print"]
    assert text(metadata.issued) == expected["issued"]
    assert metadata.issues == ()


def test_jama_subtitle_explains_the_title_conflict(real_record: RecordLoader) -> None:
    doi = "10.1001/jama.2025.3833"
    publication = normalize_openalex(real_record("openalex", doi))
    metadata = normalize_crossref(real_record("crossref", doi))

    assert metadata.title != publication.title
    assert metadata.full_title == publication.title


def test_jacc_subtitle_is_absent_from_crossref(real_record: RecordLoader) -> None:
    doi = "10.1016/j.jacc.2025.07.049"
    publication = normalize_openalex(real_record("openalex", doi))
    metadata = normalize_crossref(real_record("crossref", doi))

    assert metadata.subtitle is None
    assert publication.title == (
        f"{metadata.title}: Academic Research Consortium Position Statement"
    )


def test_month_precision_is_not_padded_to_a_day(real_record: RecordLoader) -> None:
    metadata = normalize_crossref(
        real_record("crossref", "10.1016/j.physrep.2025.11.001")
    )

    assert metadata.published_print is not None
    assert metadata.published_print.precision == "month"
    assert metadata.published_print.day is None
    assert metadata.published_print.to_date() is None


def test_unicode_survives_from_api_record_to_model(real_record: RecordLoader) -> None:
    doi = "10.1038/s41746-025-01583-5"
    publication = normalize_openalex(real_record("openalex", doi))
    metadata = normalize_crossref(real_record("crossref", doi))

    assert publication.title is not None
    assert metadata.title is not None
    assert "Alzheimer\u2019s" in publication.title
    assert "Alzheimer\u2019s" in metadata.title
    assert "\ufffd" not in publication.title + metadata.title
