from urllib.parse import quote

import httpx

from researchlens_backend.ingestions.models import CrossrefWorkResponse
from researchlens_backend.ingestions.retry import CROSSREF_RETRY
from researchlens_backend.validation.normalization import normalize_doi


class CrossrefClient:
    """Client for retrieving Crossref publication metadata."""

    def __init__(
        self,
        client: httpx.Client,
        email: str | None = None,
    ) -> None:
        self._client = client
        self._email = email

    @CROSSREF_RETRY
    def get_work(
        self,
        doi: str,
    ) -> dict[str, object] | None:
        """Retrieve publication metadata for a DOI.

        Returns None if Crossref does not contain the DOI.

        Raises:
            ValueError: If the DOI is malformed.
            httpx.HTTPError: If the HTTP request fails.
            ValidationError: If the response is malformed.
        """
        normalized_doi = normalize_doi(doi)

        if normalized_doi is None:
            raise ValueError("Invalid DOI")

        encoded_doi = quote(normalized_doi, safe="")

        params: dict[str, str] = {}

        if self._email:
            params["mailto"] = self._email

        response = self._client.get(
            f"/works/{encoded_doi}",
            params=params,
        )

        if response.status_code == 404:
            return None

        response.raise_for_status()

        work_response = CrossrefWorkResponse.model_validate(response.json())

        metadata = work_response.message
        returned_doi = metadata.get("DOI")

        if (
            not isinstance(returned_doi, str)
            or normalize_doi(returned_doi) != normalized_doi
        ):
            raise ValueError("Crossref returned a mismatched DOI")

        return metadata
