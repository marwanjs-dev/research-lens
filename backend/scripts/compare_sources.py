"""Reconcile a small sample of OpenAlex works against Crossref.

This script only acquires records and prints results. Every comparison rule
lives in researchlens_backend.reconciliation.

Run from the backend directory:

    uv run --env-file ../.env python scripts/compare_sources.py
"""

import io
import os
import sys
from collections.abc import Sequence
from itertools import islice
from time import sleep

import httpx

from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.openalex import OpenAlexClient
from researchlens_backend.ingestions.pubmed import PubMedClient
from researchlens_backend.models import (
    CrossrefMetadata,
    ExternalEvidence,
    SourceRetrieval,
)
from researchlens_backend.normalization import (
    NormalizationError,
    normalize_crossref,
    normalize_openalex,
    normalize_pubmed,
)
from researchlens_backend.reconciliation import (
    IngestionScope,
    QualityReport,
    ReconciliationResult,
    build_quality_report,
    flag_duplicates,
    reconcile_publication,
)
from researchlens_backend.reconciliation.models import CLASSIFICATIONS

INSTITUTION_ID = "I91712215"  # Saarland University
YEAR = 2025
SAMPLE_SIZE = 20
REQUEST_DELAY = 1.0


def use_utf8_stdout() -> None:
    """Write UTF-8 even when output is redirected to a file.

    A redirected stdout otherwise uses the Windows ANSI code page, which
    garbles or rejects characters such as U+2019 in titles.
    """
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")


def describe(exc: Exception) -> str:
    """Name an error without its message, which may contain a URL with a key."""
    detail = type(exc).__name__
    if isinstance(exc, httpx.HTTPStatusError):
        detail += f" (HTTP {exc.response.status_code})"
    return detail


def lookup_crossref(
    client: CrossrefClient, doi: str
) -> tuple[SourceRetrieval, CrossrefMetadata | None]:
    """Fetch and normalize the Crossref record, reporting how the lookup went."""
    try:
        raw = client.get_work(doi)
        metadata = None if raw is None else normalize_crossref(raw)
    except (httpx.HTTPError, ValueError) as exc:
        # ValidationError, JSONDecodeError and NormalizationError are ValueErrors.
        return SourceRetrieval(
            source="crossref", status="error", detail=describe(exc)
        ), None
    if metadata is None:
        return SourceRetrieval(source="crossref", status="not_found"), None
    return SourceRetrieval(source="crossref", status="retrieved"), metadata


def lookup_evidence(
    client: PubMedClient, doi: str, notes: list[str]
) -> ExternalEvidence | None:
    """Fetch PubMed evidence; a failure is reported in ``notes``, never hidden."""
    try:
        raw = client.get_summary(doi)
    except (httpx.HTTPError, ValueError) as exc:
        notes.append(f"PubMed evidence unavailable for {doi}: {describe(exc)}")
        return None
    if raw is None:
        notes.append(f"PubMed does not index {doi}; no external evidence.")
        return None
    return normalize_pubmed(doi, raw)


def reconcile_sample(
    raw_publications: Sequence[dict[str, object]],
    crossref: CrossrefClient,
    pubmed: PubMedClient | None,
    scope: IngestionScope | None = None,
) -> tuple[tuple[ReconciliationResult, ...], QualityReport, list[str]]:
    """Reconcile raw OpenAlex works; returns results, report and progress notes.

    External evidence is requested only for publications whose first
    comparison needs manual review, so it can explain a difference but never
    turn an agreement into something else.
    """
    results: list[ReconciliationResult] = []
    notes: list[str] = []
    rejected = 0

    for raw_publication in raw_publications:
        try:
            publication = normalize_openalex(raw_publication)
        except NormalizationError as exc:
            rejected += 1
            notes.append(f"Rejected an OpenAlex record: {exc}")
            continue

        metadata = None
        if publication.doi is None:
            retrieval = SourceRetrieval(source="crossref", status="not_attempted")
        else:
            retrieval, metadata = lookup_crossref(crossref, publication.doi)
            sleep(REQUEST_DELAY)

        result = reconcile_publication(publication, retrieval, metadata, scope=scope)
        if result.needs_review and pubmed is not None and publication.doi is not None:
            evidence = lookup_evidence(pubmed, publication.doi, notes)
            sleep(REQUEST_DELAY)
            if evidence is not None:
                result = reconcile_publication(
                    publication, retrieval, metadata, evidence, scope
                )
        results.append(result)

    flagged = flag_duplicates(results)
    return flagged, build_quality_report(flagged, records_rejected=rejected), notes


def cell(value: object) -> str:
    """Format a value for a Markdown-style table without changing source data."""
    if value is None:
        return "—"
    return str(value).replace("|", r"\|").replace("\r", " ").replace("\n", " ")


def print_results(results: Sequence[ReconciliationResult]) -> None:
    columns = (
        "DOI",
        "OpenAlex ID",
        "OpenAlex title",
        "Crossref",
        "DOI result",
        "Title result",
        "Year result",
        "OpenAlex year",
        "Crossref year",
        "Status",
        "Review",
    )
    print("| " + " | ".join(columns) + " |")
    print("| " + " | ".join("---" for _ in columns) + " |")
    for result in results:
        publication = result.publication
        values = (
            publication.doi,
            publication.openalex_id,
            publication.title,
            result.crossref.status,
            result.field("doi").classification,
            result.field("title").classification,
            result.field("publication_year").classification,
            publication.publication_year,
            result.field("publication_year").crossref_value,
            result.status,
            "yes" if result.needs_review else "no",
        )
        print("| " + " | ".join(cell(value) for value in values) + " |")

    print("\nDifferences and their explanations:")
    explained = False
    for result in results:
        for field in result.fields:
            if field.field == "doi" and field.classification == "equivalent":
                continue
            if field.classification == "match":
                continue
            explained = True
            review = " [manual review]" if field.needs_review else ""
            print(
                f"- {result.publication.doi or result.publication.openalex_id} | "
                f"{field.field}: {field.classification}{review} — {field.reason}"
            )
            for evidence in field.evidence:
                print(
                    f"    evidence ({evidence.source}): {evidence.description}"
                    f" = {cell(evidence.value)}"
                )
    if not explained:
        print("- none")


def percent(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate:.1%}"


def print_report(report: QualityReport) -> None:
    reconciled = report.records_reconciled
    print(f"\nQuality report — {report.records_processed} records processed")
    print(f"  Rejected (could not be normalized): {report.records_rejected}")
    print(f"  Reconciled:                         {reconciled}")
    print(
        "\nRecord level (each reconciled record is counted once per group; "
        f"denominator {reconciled}):"
    )
    print(
        f"  Unique OpenAlex IDs: {report.unique_openalex_ids} "
        f"(surplus duplicates: {report.duplicate_openalex_id_records})"
    )
    print(
        f"  Unique DOIs: {report.unique_dois} "
        f"(surplus duplicates: {report.duplicate_doi_records})"
    )
    print(
        f"  DOI: {report.doi_valid} valid, {report.doi_missing} missing, "
        f"{report.doi_invalid} invalid"
    )
    print(
        f"  Crossref: {report.crossref_retrieved} retrieved, "
        f"{report.crossref_not_found} not found, {report.crossref_errors} errors, "
        f"{report.crossref_not_attempted} not attempted"
    )
    print("  Overall status:")
    for name in CLASSIFICATIONS:
        print(f"    {name}: {getattr(report.status_counts, name)}")
    print(f"  Requiring manual review: {report.needs_review}")
    print(
        f"  With errors: {report.records_with_errors}; "
        f"with warnings: {report.records_with_warnings}"
    )

    print(
        "\nField level (rates use 'compared': records where both sources "
        "supplied a usable value):"
    )
    for summary in report.fields:
        counts = ", ".join(
            f"{name} {getattr(summary.counts, name)}" for name in CLASSIFICATIONS
        )
        print(f"  {summary.field}: {counts}")
        print(
            f"    compared {summary.compared}; agreement rate "
            f"{percent(summary.agreement_rate)}; unresolved rate "
            f"{percent(summary.unresolved_rate)}"
        )

    print("\nData quality issues (a record can appear under several codes):")
    for issue in report.issues:
        print(
            f"  {issue.severity} {issue.code}: {issue.records} records, "
            f"{issue.occurrences} occurrences"
        )
    if not report.issues:
        print("  none")
    print(
        "\nAgreement between OpenAlex and Crossref is not proof of accuracy: "
        "both draw on publisher deposits."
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

    headers = {"User-Agent": "ResearchLens/0.1.0"}
    with (
        httpx.Client(
            base_url=os.getenv(
                "RESEARCHLENS_OPENALEX_BASE_URL", "https://api.openalex.org"
            ),
            timeout=oa_timeout,
            headers=headers,
        ) as oa_http,
        httpx.Client(
            base_url=os.getenv(
                "RESEARCHLENS_CROSSREF_BASE_URL", "https://api.crossref.org"
            ),
            timeout=cr_timeout,
            headers=headers,
        ) as cr_http,
        httpx.Client(
            base_url=os.getenv(
                "RESEARCHLENS_PUBMED_BASE_URL",
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
            ),
            timeout=cr_timeout,
            headers=headers,
        ) as pm_http,
    ):
        openalex = OpenAlexClient(client=oa_http, api_key=api_key)
        crossref = CrossrefClient(client=cr_http, email=email)
        pubmed = PubMedClient(client=pm_http)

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
            print(f"OpenAlex sample retrieval failed: {describe(exc)}")
            return 1

        if len(publications) < SAMPLE_SIZE:
            print(f"Only {len(publications)} publications were returned.")
        if not publications:
            return 1

        results, report, notes = reconcile_sample(
            publications,
            crossref,
            pubmed,
            IngestionScope(institution_id=INSTITUTION_ID, year=YEAR),
        )

    print_results(results)
    if notes:
        print("\nNotes:")
        for note in notes:
            print(f"- {note}")
    print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
