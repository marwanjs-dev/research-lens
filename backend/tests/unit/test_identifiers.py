import pytest

from researchlens_backend.validation.identifiers import normalize_doi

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
    
def test_doi_normalization_idempotency():
    """Test that normalizing a DOI twice yields the same result as normalizing it once."""

    doi = "https://doi.org/10.1234/abc123"
    normalized_once = normalize_doi(doi)
    normalized_twice = normalize_doi(normalized_once)

    assert normalized_once == normalized_twice