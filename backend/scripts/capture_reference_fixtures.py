"""Capture original OpenAlex and Crossref records as reference fixtures.

Run from the backend directory:

    uv run --env-file ../.env python scripts/capture_reference_fixtures.py

Each fixture stores the untouched API record next to its provenance. PubMed
summaries are saved as independent evidence about titles and dates. The API
key is sent to OpenAlex but is never written to disk.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from time import sleep
from urllib.parse import quote

import httpx

FIXTURE_DIR = Path(__file__).parent.parent / "tests" / "fixtures" / "real"

# The four observed discrepancies plus one title containing U+2019.
DOIS = (
    "10.1016/j.physrep.2025.11.001",
    "10.1056/nejmoa2515458",
    "10.1001/jama.2025.3833",
    "10.1016/j.jacc.2025.07.049",
    "10.1038/s41746-025-01583-5",
)

# Same projection as OpenAlexClient.get_works, so fixtures match production input.
OPENALEX_SELECT = (
    "id,doi,display_name,publication_year,publication_date,type,"
    "cited_by_count,authorships,topics,primary_location"
)

# Bulky Crossref fields that no ResearchLens model reads.
CROSSREF_OMITTED_FIELDS = ("reference",)

PUBMED_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PUBMED_FIELDS = ("uid", "title", "pubdate", "epubdate", "source", "volume", "issue")


def slug(doi: str) -> str:
    return doi.replace("/", "_")


def write_fixture(name: str, provenance: dict[str, object], record: object) -> None:
    path = FIXTURE_DIR / name
    payload = {"provenance": provenance, "record": record}
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"wrote {path.name} ({path.stat().st_size} bytes)")


def pubmed_summary(http: httpx.Client, doi: str) -> dict[str, object] | None:
    """Return PubMed's summary for a DOI, or None if PubMed does not index it."""
    params = {"db": "pubmed", "retmode": "json"}
    search = http.get(
        f"{PUBMED_URL}/esearch.fcgi", params={**params, "term": f"{doi}[doi]"}
    )
    search.raise_for_status()
    ids = search.json()["esearchresult"]["idlist"]
    if len(ids) != 1:
        return None
    summary = http.get(f"{PUBMED_URL}/esummary.fcgi", params={**params, "id": ids[0]})
    summary.raise_for_status()
    record = summary.json()["result"][ids[0]]
    return {field: record.get(field) for field in PUBMED_FIELDS}


def main() -> int:
    api_key = os.getenv("RESEARCHLENS_OPENALEX_API_KEY", "").strip()
    if not api_key:
        print("Missing RESEARCHLENS_OPENALEX_API_KEY.")
        return 1
    email = os.getenv("RESEARCHLENS_CROSSREF_EMAIL", "").strip()

    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "ResearchLens/0.1.0"}

    with httpx.Client(timeout=30, headers=headers) as http:
        pubmed: dict[str, object] = {}
        for doi in DOIS:
            pubmed[doi] = pubmed_summary(http, doi)
            sleep(0.5)

            crossref_url = f"https://api.crossref.org/works/{quote(doi, safe='')}"
            response = http.get(crossref_url, params={"mailto": email} if email else {})
            response.raise_for_status()
            record = response.json()["message"]
            omitted = [f for f in CROSSREF_OMITTED_FIELDS if record.pop(f, None)]
            write_fixture(
                f"crossref_{slug(doi)}.json",
                {
                    "source": "Crossref REST API",
                    "doi": doi,
                    "url": crossref_url,
                    "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "omitted_fields": omitted,
                },
                record,
            )

            openalex_url = f"https://api.openalex.org/works/doi:{doi}"
            response = http.get(
                openalex_url,
                params={"select": OPENALEX_SELECT, "api_key": api_key},
            )
            if response.status_code != 200:
                # Never print the response URL: it contains the API key.
                print(f"OpenAlex lookup failed for {doi}: HTTP {response.status_code}")
                return 1
            write_fixture(
                f"openalex_{slug(doi)}.json",
                {
                    "source": "OpenAlex API",
                    "doi": doi,
                    "url": openalex_url,
                    "select": OPENALEX_SELECT,
                    "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "omitted_fields": [],
                },
                response.json(),
            )

        write_fixture(
            "pubmed_evidence.json",
            {
                "source": "NCBI PubMed E-utilities (esearch + esummary)",
                "url": PUBMED_URL,
                "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "note": "null means PubMed returned no unique record for the DOI.",
            },
            pubmed,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
