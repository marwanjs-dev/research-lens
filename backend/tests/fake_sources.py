"""Scripted stand-ins for the OpenAlex and Crossref APIs.

``FakeSources`` answers the HTTP requests the real clients make, through
httpx's mock transport, so the complete ingestion code path runs (clients,
retries, pagination, validation) without any network access. Tests script
failures per request and read back what was asked.
"""

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx

from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.openalex import OpenAlexClient

API_KEY = "test-openalex-key-do-not-leak"
SAARLAND_ID = "I91712215"
HEIDELBERG_ID = "I223822909"
_BASE = json.loads(
    (
        Path(__file__).parent / "fixtures" / "synthetic" / "openalex_complete.json"
    ).read_text(encoding="utf-8")
)

Reply = int | Exception | dict[str, Any]


def institution(openalex_id: str, name: str, country: str = "DE") -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{openalex_id}",
        "display_name": name,
        "ror": "https://ror.org/01jdpyv68" if openalex_id == SAARLAND_ID else None,
        "country_code": country,
    }


SAARLAND = institution(SAARLAND_ID, "Saarland University")
HEIDELBERG = institution(HEIDELBERG_ID, "Heidelberg University")


def work(
    number: int,
    *,
    doi: str | None = "",
    year: int = 2025,
    citations: int | None = None,
    institutions: tuple[str, ...] = (SAARLAND_ID,),
    title: str | None = None,
    topics: tuple[str, ...] = ("T1",),
) -> dict[str, Any]:
    """A complete OpenAlex work; ``doi=""`` derives a DOI from the number."""
    record: dict[str, Any] = copy.deepcopy(_BASE)
    record["id"] = f"https://openalex.org/W{number}"
    record["doi"] = f"https://doi.org/10.5555/work-{number}" if doi == "" else doi
    record["display_name"] = title or f"Study number {number}"
    record["publication_year"] = year
    record["publication_date"] = f"{year}-03-01"
    record["cited_by_count"] = number if citations is None else citations
    record["authorships"][0]["institutions"] = [
        {"id": f"https://openalex.org/{item}", "display_name": f"Institution {item}"}
        for item in institutions
    ]
    record["topics"] = [
        {
            "id": f"https://openalex.org/{item}",
            "display_name": f"Topic {item}",
            "score": 0.9,
        }
        for item in topics
    ]
    return record


def crossref_record(openalex_work: dict[str, Any]) -> dict[str, Any]:
    """A Crossref record that agrees with the OpenAlex work in title and date."""
    year = openalex_work["publication_year"]
    day = {"date-parts": [[year, 3, 1]]}
    return {
        "DOI": openalex_work["doi"].split("doi.org/")[-1].removeprefix("doi:").lower(),
        "title": [openalex_work["display_name"]],
        "published": day,
        "published-print": day,
        "issued": day,
    }


class FakeSources:
    """OpenAlex and Crossref, scripted.

    works             what OpenAlex returns for any works query, in order
    page_size         how many works OpenAlex puts on a page
    institutions      institutions OpenAlex knows, by ID
    crossref          Crossref's answer per DOI; DOIs not listed get a record
                      agreeing with the OpenAlex work (None means 404)
    openalex_replies  scripted replies for the n-th works request (0-based):
                      an int is an HTTP status, an Exception is raised
    crossref_replies  the same per DOI, consumed one per request
    """

    def __init__(
        self,
        works: list[Any],
        *,
        page_size: int = 100,
        institutions: tuple[dict[str, Any], ...] = (SAARLAND, HEIDELBERG),
        crossref: dict[str, dict[str, Any] | None] | None = None,
    ) -> None:
        self.works = works
        self.page_size = page_size
        self.institutions = {
            item["id"].rsplit("/", 1)[-1]: item for item in institutions
        }
        self.crossref = crossref or {}
        self.openalex_replies: dict[int, list[Reply]] = {}
        self.crossref_replies: dict[str, list[Reply]] = {}
        self.institution_replies: list[Reply] = []
        self.repeat_cursor = False
        self.works_requests: list[httpx.URL] = []
        self.crossref_requests: list[str] = []
        self.search_results: list[Any] = list(institutions)

    # --- clients -----------------------------------------------------------

    def clients(self) -> tuple[OpenAlexClient, CrossrefClient]:
        openalex = httpx.Client(
            base_url="https://api.openalex.org",
            transport=httpx.MockTransport(self._openalex),
        )
        crossref = httpx.Client(
            base_url="https://api.crossref.org",
            transport=httpx.MockTransport(self._crossref),
        )
        return (
            OpenAlexClient(client=openalex, api_key=API_KEY),
            CrossrefClient(client=crossref, email=None),
        )

    # --- OpenAlex ----------------------------------------------------------

    def _openalex(self, request: httpx.Request) -> httpx.Response:
        assert request.url.params["api_key"] == API_KEY
        path = request.url.path
        if path == "/institutions":
            return httpx.Response(
                200, json={"results": self.search_results}, request=request
            )
        if path.startswith("/institutions/"):
            scripted = self._scripted(self.institution_replies, request)
            if scripted is not None:
                return scripted
            found = self.institutions.get(path.rsplit("/", 1)[-1])
            if found is None:
                return httpx.Response(404, json={"error": "not found"}, request=request)
            return httpx.Response(200, json=found, request=request)
        assert path == "/works"
        self.works_requests.append(request.url)
        cursor = request.url.params["cursor"]
        index = 0 if cursor == "*" else int(cursor.removeprefix("page-"))
        scripted = self._scripted(self.openalex_replies.get(index, []), request)
        if scripted is not None:
            return scripted
        start = index * self.page_size
        results = self.works[start : start + self.page_size]
        more = start + self.page_size < len(self.works)
        next_cursor = f"page-{index + 1}" if more else None
        if self.repeat_cursor and more:
            next_cursor = cursor
        return httpx.Response(
            200,
            json={
                "meta": {"count": len(self.works), "next_cursor": next_cursor},
                "results": results,
            },
            request=request,
        )

    # --- Crossref ----------------------------------------------------------

    def _crossref(self, request: httpx.Request) -> httpx.Response:
        doi = unquote(
            request.url.raw_path.decode().split("?")[0].removeprefix("/works/")
        )
        self.crossref_requests.append(doi)
        scripted = self._scripted(self.crossref_replies.get(doi, []), request)
        if scripted is not None:
            return scripted
        if doi in self.crossref:
            record = self.crossref[doi]
        else:
            source = next(
                (
                    item
                    for item in self.works
                    if (item.get("doi") or "").lower().endswith(doi)
                ),
                None,
            )
            record = None if source is None else crossref_record(source)
        if record is None:
            return httpx.Response(404, text="Resource not found.", request=request)
        return httpx.Response(200, json={"message": record}, request=request)

    @staticmethod
    def _scripted(
        replies: list[Reply], request: httpx.Request
    ) -> httpx.Response | None:
        if not replies:
            return None
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx.Response(reply, json={"error": "scripted"}, request=request)
        return httpx.Response(200, json=reply, request=request)


Handler = Callable[[httpx.Request], httpx.Response]
