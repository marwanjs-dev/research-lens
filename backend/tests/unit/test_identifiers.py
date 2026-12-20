import pytest

from researchlens_backend.validation.identifiers import (
    normalize_doi,
    normalize_openalex_id,
    normalize_orcid,
    normalize_ror,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("10.1234/abc123", "10.1234/abc123"),
        ("https://doi.org/10.1234/abc123", "10.1234/abc123"),
        ("HTTPS://DOI.ORG/10.1234/ABC123", "10.1234/abc123"),
        ("  10.1234/abc123  ", "10.1234/abc123"),
        ("invalid_doi", None),
        (None, None),
    ],
)
def test_normalize_doi(
    value: str | None,
    expected: str | None,
) -> None:
    """Test the normalize_doi function."""

    assert normalize_doi(value) == expected


def test_doi_normalization_idempotency() -> None:
    """Normalizing a DOI twice yields the same result as normalizing it once."""

    doi = "https://doi.org/10.1234/abc123"
    normalized_once = normalize_doi(doi)
    normalized_twice = normalize_doi(normalized_once)

    assert normalized_once == normalized_twice


@pytest.mark.parametrize(
    ("value", "prefix", "expected"),
    [
        ("https://openalex.org/W4408974044", "W", "W4408974044"),
        ("W4408974044", "W", "W4408974044"),
        ("  https://openalex.org/w4408974044 ", "W", "W4408974044"),
        ("https://openalex.org/I91712215", "I", "I91712215"),
        # An author ID is not a work ID.
        ("https://openalex.org/A5026755624", "W", None),
        ("https://openalex.org/W", "W", None),
        ("https://example.org/W123", "W", None),
        ("W123abc", "W", None),
        ("", "W", None),
        (None, "W", None),
    ],
)
def test_normalize_openalex_id(
    value: str | None, prefix: str, expected: str | None
) -> None:
    assert normalize_openalex_id(value, prefix) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://orcid.org/0000-0002-3862-8333", "0000-0002-3862-8333"),
        ("0000-0002-3862-8333", "0000-0002-3862-8333"),
        # The final character may be the checksum letter X.
        ("https://orcid.org/0000-0001-5109-370x", "0000-0001-5109-370X"),
        ("0000-0002-3862-833", None),
        ("0000000238628333", None),
        ("https://orcid.org/", None),
        (None, None),
    ],
)
def test_normalize_orcid(value: str | None, expected: str | None) -> None:
    assert normalize_orcid(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://ror.org/043j0f473", "043j0f473"),
        ("043J0F473", "043j0f473"),
        # ROR IDs start with 0 and never contain the letters i, l, o or u.
        ("https://ror.org/143j0f473", None),
        ("https://ror.org/04lj0f473", None),
        ("https://ror.org/043j0f47", None),
        (None, None),
    ],
)
def test_normalize_ror(value: str | None, expected: str | None) -> None:
    assert normalize_ror(value) == expected
