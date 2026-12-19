import pytest

from researchlens_backend.core.config import settings
from researchlens_backend.ingestions.openalex import OpenAlexClient


@pytest.mark.live
def test_search_institutions_live() -> None:
    if settings.openalex_api_key is None:
        pytest.skip("OpenAlex API key is missing")

    # Arrange
    client = OpenAlexClient(
        base_url=str(settings.openalex_base_url),
        api_key=settings.openalex_api_key.get_secret_value(),
        timeout=15.0,
    )

    # Act
    institutions = client.search_institutions(
        query="Saarland University"
    )

    # Assert
    assert isinstance(institutions, dict)
    assert institutions["meta"]["count"] > 0
    assert len(institutions["results"]) > 0

    assert any(
        institution["id"] == "https://openalex.org/I91712215"
        for institution in institutions["results"]
    )
    
    
@pytest.mark.live
def test_get_works_live() -> None:
    if settings.openalex_api_key is None:
        pytest.skip("OpenAlex API key is missing")

    client = OpenAlexClient(
        base_url=str(settings.openalex_base_url),
        api_key=settings.openalex_api_key.get_secret_value(),
        timeout=15.0,
    )

    works = client.get_works(
        institution_id="https://openalex.org/I91712215",
        year=2022,
        per_page=5,
    )

    assert isinstance(works, dict)
    assert works["meta"]["count"] > 0
    assert 0 < len(works["results"]) <= 5

    assert all(
        work["publication_year"] == 2022
        for work in works["results"]
    )