import httpx
import pytest

from researchlens_backend.core.config import settings
from researchlens_backend.ingestions.models import OpenAlexWorksPage
from researchlens_backend.ingestions.openalex import OpenAlexClient


@pytest.mark.live
def test_search_institutions_live() -> None:
    api_key = settings.openalex_api_key
    if api_key is None:
        pytest.skip("OpenAlex API key is missing")

    with httpx.Client(
        base_url=settings.openalex_base_url,
        timeout=settings.openalex_timeout,
    ) as http_client:
        client = OpenAlexClient(
            client=http_client,
            api_key=api_key.get_secret_value(),
        )

        institutions = client.search_institutions(query="Saarland University")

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
    api_key = settings.openalex_api_key
    if api_key is None:
        pytest.skip("OpenAlex API key is missing")

    with httpx.Client(
        base_url=settings.openalex_base_url,
        timeout=settings.openalex_timeout,
    ) as http_client:
        client = OpenAlexClient(
            client=http_client,
            api_key=api_key.get_secret_value(),
        )

        works: OpenAlexWorksPage = client.get_works(
            institution_id="https://openalex.org/I91712215",
            year=2022,
            per_page=5,
        )

    assert isinstance(works, OpenAlexWorksPage)
    assert works.meta.count > 0
    assert 0 < len(works.results) <= 5

    assert all(work["publication_year"] == 2022 for work in works.results)


@pytest.mark.live
def test_selected_keys_in_works_response() -> None:
    api_key = settings.openalex_api_key
    if api_key is None:
        pytest.skip("OpenAlex API key is missing")

    with httpx.Client(
        base_url=settings.openalex_base_url,
        timeout=settings.openalex_timeout,
    ) as http_client:
        client = OpenAlexClient(
            client=http_client,
            api_key=api_key.get_secret_value(),
        )

        works: OpenAlexWorksPage = client.get_works(
            institution_id="https://openalex.org/I91712215",
            year=2022,
            per_page=5,
        )

    expected_keys = {
        "id",
        "doi",
        "display_name",
        "publication_year",
        "publication_date",
        "type",
        "cited_by_count",
    }

    for work in works.results:
        assert expected_keys.issubset(work.keys())
