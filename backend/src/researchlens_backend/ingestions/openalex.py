from collections.abc import Iterator
from typing import Any, cast

import httpx

from researchlens_backend.ingestions.models import OpenAlexWorksPage
from researchlens_backend.ingestions.retry import OPENALEX_RETRY


class OpenAlexClient:
    """Client for communicating with the OpenAlex API."""

    def __init__(
        self,
        client: httpx.Client,
        api_key: str,
    ) -> None:
        self._client = client
        self._api_key = api_key

    @OPENALEX_RETRY
    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """
        Send a GET request to the OpenAlex API and return the JSON response.
        """
        response = self._client.get(
            path,
            params={**params, "api_key": self._api_key},
        )
        response.raise_for_status()
        return cast(dict[str, Any], response.json())

    def search_institutions(self, query: str) -> dict[str, Any]:
        """
        Search for institutions in OpenAlex based on a query string.
        """
        return self._get(
            "/institutions",
            params={"search": query},
        )

    def get_works(
        self, institution_id: str, year: int, cursor: str = "*", per_page: int = 100
    ) -> OpenAlexWorksPage:
        """
        Retrieve scholarly works from OpenAlex for a given
        institution and publication year.
        """
        response = self._get(
            "/works",
            params={
                "api_key": self._api_key,
                "filter": (f"institutions.id:{institution_id},publication_year:{year}"),
                "per_page": per_page,
                "cursor": cursor,
                "select": (
                    "id,doi,display_name,publication_year,"
                    "publication_date,type,cited_by_count,"
                    "authorships,topics,primary_location"
                ),
            },
        )
        return OpenAlexWorksPage.model_validate(response)

    def iter_pages(
        self,
        institution_id: str,
        year: int,
        per_page: int = 100,
    ) -> Iterator[OpenAlexWorksPage]:
        """Iterate over pages of scholarly works."""

        cursor: str | None = "*"
        seen_cursors: set[str] = set()

        while cursor:
            if cursor in seen_cursors:
                raise RuntimeError("Repeated OpenAlex pagination cursor")

            seen_cursors.add(cursor)

            works_response = self.get_works(
                institution_id=institution_id,
                year=year,
                cursor=cursor,
                per_page=per_page,
            )

            yield works_response

            cursor = works_response.meta.next_cursor

    def iter_works(
        self,
        institution_id: str,
        year: int,
        per_page: int = 100,
    ) -> Iterator[dict[str, object]]:
        """Iterate over individual scholarly works."""

        for page in self.iter_pages(
            institution_id=institution_id,
            year=year,
            per_page=per_page,
        ):
            yield from page.results
