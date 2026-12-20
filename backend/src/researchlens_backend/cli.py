"""Command line access to the ingestion service.

    python -m researchlens_backend.cli search "Saarland University"
    python -m researchlens_backend.cli ingest --institution-id I91712215 \
        --from-year 2025 --to-year 2025 --limit 20

Inside Docker Compose (where the database is reachable):

    docker compose exec backend /app/.venv/bin/python -m researchlens_backend.cli \
        ingest ...

The same IngestionService serves the API; this module only parses arguments
and prints.
"""

import argparse
import io
import sys
from collections.abc import Sequence

import httpx
from pydantic import ValidationError
from pymongo.errors import PyMongoError

from researchlens_backend.core.config import Settings
from researchlens_backend.core.logging import configure_logging
from researchlens_backend.db.indexes import ensure_indexes
from researchlens_backend.db.mongodb import create_client, get_database
from researchlens_backend.services.ingestion import (
    AmbiguousInstitutionError,
    IngestionError,
    IngestionReport,
    IngestionRequest,
    IngestionService,
    build_ingestion_service,
)


def format_report(report: IngestionReport) -> str:
    run, counters = report.run, report.run.counters
    period = f"{run.year}" if run.to_year is None else f"{run.year}-{run.to_year}"
    lines = [
        f"Institution      {report.institution.name} ({run.institution_id})",
        f"Period / limit   {period} / {run.record_limit}",
        f"Run              {run.run_id}",
        f"Status           {run.status}" + (f" ({run.error})" if run.error else ""),
        f"Retrieval        {run.retrieval_stop}; source reports {run.available} "
        "matching works",
        "",
        "Every retrieved record ends in exactly one of:",
        f"  retrieved              {counters.retrieved}",
        f"    invalid (rejected)   {counters.invalid}",
        f"    repeated input       {counters.duplicates}",
        f"    stored (processed)   {counters.processed}",
        f"    not stored (db)      {counters.persistence_failures}",
        "Of the stored records:",
        f"  inserted / updated / unchanged   {counters.inserted} / "
        f"{counters.updated} / {counters.unchanged}",
        "  Crossref   "
        + ", ".join(
            f"{name}={value}"
            for name, value in run.crossref_outcomes.model_dump().items()
        ),
        "  Reconciliation   "
        + ", ".join(
            f"{name}={value}"
            for name, value in run.reconciliation_outcomes.model_dump().items()
            if value
        ),
        f"  needing review   {run.needs_review}",
        f"  with identity conflicts   {counters.identity_conflicts}",
    ]
    lines += [
        f"  quality issue {issue.code} ({issue.severity}): {issue.records} record(s)"
        for issue in report.quality.issues
    ]
    lines += [f"  rejected {item.identifier}: {item.reason}" for item in run.rejections]
    lines += [
        f"  source failure {item.source} {item.identifier or ''}: {item.detail}"
        for item in run.source_failures
    ]
    return "\n".join(lines)


def _ingest(service: IngestionService, options: argparse.Namespace) -> int:
    institution_id = options.institution_id
    if institution_id is None:
        try:
            institution_id = service.select_institution(
                options.institution_name
            ).openalex_id
        except AmbiguousInstitutionError as exc:
            print(f"{exc}. Choose one with --institution-id:")
            for candidate in exc.candidates:
                print(f"  {candidate.openalex_id}  {candidate.name}")
            return 2
    try:
        request = IngestionRequest(
            institution_id=institution_id,
            from_year=options.from_year,
            to_year=options.to_year or options.from_year,
            limit=options.limit,
        )
    except ValidationError as exc:
        for problem in exc.errors():
            print(f"invalid request: {problem['msg']}")
        return 2
    report = service.run(request)
    print(report.model_dump_json(indent=2) if options.json else format_report(report))
    return 0 if report.run.status == "completed" else 1


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="researchlens")
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search", help="find an institution in OpenAlex")
    search.add_argument("query")
    ingest = commands.add_parser("ingest", help="ingest publications")
    chosen = ingest.add_mutually_exclusive_group(required=True)
    chosen.add_argument("--institution-id")
    chosen.add_argument("--institution-name")
    ingest.add_argument("--from-year", type=int, required=True)
    ingest.add_argument("--to-year", type=int)
    ingest.add_argument("--limit", type=int, default=20)
    ingest.add_argument("--json", action="store_true", help="print the full report")
    options = parser.parse_args(arguments)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

    configure_logging()
    config = Settings()
    with (
        httpx.Client(
            base_url=config.openalex_base_url, timeout=config.openalex_timeout
        ) as openalex_http,
        httpx.Client(
            base_url=config.crossref_base_url, timeout=config.crossref_timeout
        ) as crossref_http,
        create_client(config) as mongo_client,
    ):
        database = get_database(mongo_client, config)
        service = build_ingestion_service(
            config,
            openalex_http=openalex_http,
            crossref_http=crossref_http,
            database=database,
        )
        try:
            if options.command == "search":
                for institution in service.search_institutions(options.query):
                    print(
                        f"{institution.openalex_id}  {institution.name}  "
                        f"({institution.country_code or '??'})"
                    )
                return 0
            ensure_indexes(database)
            return _ingest(service, options)
        except IngestionError as exc:
            print(f"ingestion could not start: {exc}")
            return 2
        except PyMongoError as exc:
            print(f"database unavailable: {type(exc).__name__}")
            return 3


if __name__ == "__main__":
    raise SystemExit(main())
