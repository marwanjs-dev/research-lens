"""Compare a small sample of OpenAlex works with Crossref metadata."""

import io
import os
import sys
from collections import Counter
from itertools import islice
from time import sleep
from typing import Literal

import httpx

from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.openalex import OpenAlexClient
from researchlens_backend.models import Publication
from researchlens_backend.normalization import (
    NormalizationError,
    normalize_crossref,
    normalize_openalex,
)

INSTITUTION_ID = "I91712215"  # Saarland University
YEAR = 2025
SAMPLE_SIZE = 20
REQUEST_DELAY = 1.0

Result = Literal["Match", "Conflict", "Missing metadata", "Retrieval error"]
FieldResult = Literal["Match", "Conflict", "Missing"]


def use_utf8_stdout() -> None:
    """Write UTF-8 even when output is redirected to a file.

    A redirected stdout otherwise uses the Windows ANSI code page, which
    garbles or rejects characters such as U+2019 in titles.
    """
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")


def normalize_title(title: str) -> str:
    """Ignore case and whitespace only; keep original values for display."""
    return " ".join(title.split()).casefold()


def compare_titles(left: str | None, right: str | None) -> FieldResult:
    if left is None or right is None:
        return "Missing"
    return "Match" if normalize_title(left) == normalize_title(right) else "Conflict"


def compare_years(left: int | None, right: int | None) -> FieldResult:
    if left is None or right is None:
        return "Missing"
    return "Match" if left == right else "Conflict"


def cell(value: str | int | None) -> str:
    """Format a value for a Markdown-style table without changing source data."""
    if value is None:
        return "—"
    return str(value).replace("|", r"\|").replace("\r", " ").replace("\n", " ")


def reconcile(publications: list[dict[str, object]], crossref: CrossrefClient) -> None:
    outcomes: Counter[Result] = Counter()
    title_outcomes: Counter[FieldResult] = Counter()
    year_outcomes: Counter[FieldResult] = Counter()
    missing_reasons: Counter[str] = Counter()

    columns = (
        "DOI",
        "OpenAlex ID",
        "OpenAlex title",
        "Crossref title",
        "OpenAlex year",
        "Crossref published",
        "Online",
        "Print",
        "Result",
        "Details",
    )
    print("| " + " | ".join(columns) + " |")
    print("| " + " | ".join("---" for _ in columns) + " |")

    for raw_publication in publications:
        publication: Publication | None
        try:
            publication = normalize_openalex(raw_publication)
        except NormalizationError:
            publication = None
        doi = publication.doi if publication else None
        oa_title = publication.title if publication else None
        oa_year = publication.publication_year if publication else None
        cr_title: str | None = None
        cr_year: int | None = None
        online_year: int | None = None
        print_year: int | None = None
        result: Result
        detail: str
        if publication is None:
            result = "Missing metadata"
            detail = "Invalid OpenAlex record"
            missing_reasons[detail] += 1
        elif doi is None:
            result = "Missing metadata"
            detail = (
                "Missing DOI" if publication.doi_status == "missing" else "Invalid DOI"
            )
            missing_reasons[detail] += 1
        else:
            try:
                raw_metadata = crossref.get_work(doi)
                metadata = (
                    None if raw_metadata is None else normalize_crossref(raw_metadata)
                )
            except (httpx.HTTPError, ValueError) as exc:
                # ValidationError, JSONDecodeError and NormalizationError
                # all inherit ValueError.
                result = "Retrieval error"
                detail = type(exc).__name__
                if isinstance(exc, httpx.HTTPStatusError):
                    detail += f" (HTTP {exc.response.status_code})"
            else:
                if metadata is None:
                    result = "Missing metadata"
                    detail = "Crossref record not found"
                    missing_reasons[detail] += 1
                else:
                    # Crossref stores the subtitle separately; OpenAlex joins it.
                    cr_title = metadata.full_title
                    cr_year = metadata.published_year
                    online_year = metadata.published_online_year
                    print_year = metadata.published_print_year

                    title_result = compare_titles(oa_title, cr_title)
                    year_result = compare_years(oa_year, cr_year)
                    title_outcomes[title_result] += 1
                    year_outcomes[year_result] += 1
                    detail = f"Title: {title_result}; year: {year_result}"
                    # Known disagreements take precedence over missing fields.
                    if "Conflict" in (title_result, year_result):
                        result = "Conflict"
                    elif "Missing" in (title_result, year_result):
                        result = "Missing metadata"
                        missing_reasons["Missing title or published year"] += 1
                    else:
                        result = "Match"
            finally:
                # Rate-limit lookups, including failures; the client handles retries.
                sleep(REQUEST_DELAY)
        outcomes[result] += 1
        values = (
            doi,
            publication.openalex_id if publication else None,
            oa_title,
            cr_title,
            oa_year,
            cr_year,
            online_year,
            print_year,
            result,
            detail,
        )
        print("| " + " | ".join(cell(value) for value in values) + " |")

    total = len(publications)
    print(f"\nReconciliation results — {total} publications")
    print(f"Metadata agreement:    {outcomes['Match']}")
    print(f"Disagreement:          {outcomes['Conflict']}")
    print(f"Missing metadata:      {outcomes['Missing metadata']}")
    print(f"Retrieval failure:     {outcomes['Retrieval error']}")
    print(f"Total classified:      {sum(outcomes.values())}/{total}")

    print("\nMissing metadata breakdown (exclusive record outcomes):")
    for reason in (
        "Invalid OpenAlex record",
        "Missing DOI",
        "Invalid DOI",
        "Crossref record not found",
        "Missing title or published year",
    ):
        print(f"  {reason}: {missing_reasons[reason]}")
    print("\nField-level comparison (Crossref records retrieved only):")
    for label, counts in (("Title", title_outcomes), ("Year", year_outcomes)):
        print(
            f"  {label}: {counts['Match']} match, "
            f"{counts['Conflict']} conflict, {counts['Missing']} missing"
        )


def main() -> int:
    use_utf8_stdout()
    # uv --env-file loads the same environment variables as the application.
    api_key = os.getenv("RESEARCHLENS_OPENALEX_API_KEY", "").strip()
    if not api_key:
        print("Missing RESEARCHLENS_OPENALEX_API_KEY.")
        return 1

    email = os.getenv("RESEARCHLENS_CROSSREF_EMAIL", "").strip() or None
    if email is None:
        print("No Crossref contact email configured; using the public API pool.")

    try:
        oa_timeout = float(os.getenv("RESEARCHLENS_OPENALEX_TIMEOUT", "15"))
        cr_timeout = float(os.getenv("RESEARCHLENS_CROSSREF_TIMEOUT", "15"))
    except ValueError:
        print("Invalid HTTP timeout configuration.")
        return 1

    with (
        httpx.Client(
            base_url=os.getenv(
                "RESEARCHLENS_OPENALEX_BASE_URL", "https://api.openalex.org"
            ),
            timeout=oa_timeout,
            headers={"User-Agent": "ResearchLens/0.1.0"},
        ) as oa_http,
        httpx.Client(
            base_url=os.getenv(
                "RESEARCHLENS_CROSSREF_BASE_URL", "https://api.crossref.org"
            ),
            timeout=cr_timeout,
            headers={"User-Agent": "ResearchLens/0.1.0"},
        ) as cr_http,
    ):
        openalex = OpenAlexClient(client=oa_http, api_key=api_key)
        crossref = CrossrefClient(client=cr_http, email=email)

        print(f"Saarland University | {YEAR} | Requested: {SAMPLE_SIZE} works")
        try:
            publications = list(
                islice(
                    openalex.iter_works(
                        institution_id=INSTITUTION_ID,
                        year=YEAR,
                        per_page=SAMPLE_SIZE,
                    ),
                    SAMPLE_SIZE,
                )
            )
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            # Never print a raw OpenAlex HTTP exception: its URL may contain a key.
            print(f"OpenAlex sample retrieval failed: {type(exc).__name__}")
            if isinstance(exc, httpx.HTTPStatusError):
                print(f"HTTP status: {exc.response.status_code}")
            return 1

        if len(publications) < SAMPLE_SIZE:
            print(f"Only {len(publications)} publications were returned.")
        if not publications:
            return 1

        reconcile(publications, crossref)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
