from typing import Any, cast
from urllib import response
from researchlens_backend.core.config import settings


import httpx

class OpenAlexClient:
    """Client for communicating with the OpenAlex API."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        
    def search_institutions(self, query: str) -> dict[str, Any]:
        """
        Search for institutions in OpenAlex based on a query string.
        """
        with httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout,
        ) as client:
            response = client.get(
                "/institutions",
                params={
                    "api_key": self.api_key,
                    "search": query,
                },
            )
            response.raise_for_status()
        return cast(dict[str, Any], response.json())

    def get_works(self,institution_id: str, year: int, cursor: str = "*", per_page: int = 100) -> dict[str, Any]:
        """
        Retrieve scholarly works from OpenAlex for a given
        institution and publication year.
        """
        # send a get request to the OpenAlex API to works using query parameters and return the response
        with httpx.Client(
            base_url=settings.openalex_base_url,
            timeout=10.0,
        ) as client:
            response = client.get(
                "/works",
                params={
                    "api_key": settings.openalex_api_key.get_secret_value(),
                    "filter": (
                        f"institutions.id:{institution_id},"
                        f"publication_year:{year}"
                    ),
                    "per_page": per_page,
                    "cursor": cursor,
                    "select": (
                        "id,doi,display_name,publication_year,"
                        "publication_date,type,cited_by_count,"
                        "authorships,topics,primary_location"
                    ),
                },
            )
            response.raise_for_status()
        return cast(dict[str, Any], response.json())