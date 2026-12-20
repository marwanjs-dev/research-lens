from collections.abc import Mapping

import httpx

from researchlens_backend.ingestions.retry import CROSSREF_RETRY
from researchlens_backend.validation.identifiers import normalize_doi


class PubMedClient:
    """Client for PubMed's E-utilities, used to gather independent evidence."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    @CROSSREF_RETRY
    def get_summary(self, doi: str) -> dict[str, object] | None:
        """Retrieve PubMed's summary record for a DOI.

        Returns None unless PubMed indexes exactly one article under the DOI.

        Raises:
            ValueError: If the DOI or the response is malformed, or PubMed
                returns a record for a different DOI.
            httpx.HTTPError: If an HTTP request fails.
        """
        normalized_doi = normalize_doi(doi)
        if normalized_doi is None:
            raise ValueError("Invalid DOI")

        params = {"db": "pubmed", "retmode": "json"}
        search = self._client.get(
            "/esearch.fcgi", params={**params, "term": f"{normalized_doi}[doi]"}
        )
        search.raise_for_status()
        ids = _mapping(search.json(), "esearchresult").get("idlist")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ValueError("Malformed PubMed search response")
        if len(ids) != 1:
            return None

        response = self._client.get("/esummary.fcgi", params={**params, "id": ids[0]})
        response.raise_for_status()
        summary = dict(_mapping(_mapping(response.json(), "result"), ids[0]))

        article_ids = summary.get("articleids")
        dois = {
            normalize_doi(entry["value"])
            for entry in (article_ids if isinstance(article_ids, list) else [])
            if isinstance(entry, Mapping)
            and entry.get("idtype") == "doi"
            and isinstance(entry.get("value"), str)
        }
        if dois != {normalized_doi}:
            raise ValueError("PubMed returned a mismatched DOI")

        return summary


def _mapping(value: object, key: str) -> Mapping[str, object]:
    inner = value.get(key) if isinstance(value, Mapping) else None
    if not isinstance(inner, Mapping):
        raise ValueError("Malformed PubMed response")
    return inner
