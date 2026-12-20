# ResearchLens

An evidence-verified research intelligence platform
for institutional scholarly data ingestion,
validation, analytics, and automated testing.

## Project status

Under active development.

## Technology stack

- Python
- FastAPI
- Pydantic
- MongoDB
- HTTPX and Tenacity
- UV
- pytest
- Ruff
- mypy

## Backend development

From the repository root:

    cd backend
    uv sync --locked
    uv run python -m uvicorn researchlens_backend.main:app --reload

## Running tests

From the backend directory:

    uv run python -m pytest

Tests marked `live` call the real APIs and are skipped without an OpenAlex
API key. To run only the offline suite with coverage:

    uv run python -m pytest -m "not live" --cov

## Quality gate

From the backend directory:

    uv sync --locked
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy
    uv run python -m pytest -m "not live" --cov

## Canonical data models

`researchlens_backend.models` defines the shared, strictly typed
representation of scholarly data: `Publication`, `Author`, `Institution`,
`Topic`, `Source`, `CrossrefMetadata`, `PartialDate` and `DataIssue`.

- Models are immutable and never coerce types.
- `None` means "unknown". A citation count of `0` is a real value.
- Invalid values, such as a negative citation count, are rejected.
- `PartialDate` keeps the precision the source gave. "2026" stays a year and
  is never turned into an invented calendar date.
- `Publication.doi_status` tells a missing DOI from an invalid one.
- `CrossrefMetadata` keeps title and subtitle apart, and keeps the published,
  online, print and issued dates apart, because they mean different things.

## Normalization

`researchlens_backend.normalization` converts raw API records into the
canonical models:

    from researchlens_backend.normalization import (
        normalize_crossref,
        normalize_openalex,
    )

    publication = normalize_openalex(raw_openalex_work)
    metadata = normalize_crossref(raw_crossref_message)

Both functions are pure: no network, database or file access. A missing
optional value becomes `None`. A value that is present but unusable becomes
`None` and is recorded in the model's `issues`, so one bad field never
discards a publication and never passes as valid data. Only a record without
a usable identity raises `NormalizationError`.

## Reconciliation and data quality

`researchlens_backend.reconciliation` compares an OpenAlex publication with
its Crossref record and explains each difference instead of only detecting it:

    from researchlens_backend.reconciliation import (
        build_quality_report,
        flag_duplicates,
        reconcile_publication,
    )

    result = reconcile_publication(publication, retrieval, crossref, evidence)
    report = build_quality_report(flag_duplicates([result]))

DOI, title and publication year are each classified as `match`, `equivalent`,
`explained_difference`, `conflict`, `missing`, `invalid` or `retrieval_error`.

- A difference counts as explained only when source metadata or a third
  source (PubMed) supplies evidence. A one-year gap, a shared title prefix or
  a similarity score never does.
- Records with different DOIs are never compared as the same publication.
- Unresolved conflicts and invalid values are flagged for manual review.
- Each publication gets one overall status, and keeps every field result and
  data quality issue.
- The quality report states its denominators. Agreement between sources is
  not the same as accuracy.

All of these functions are pure; only the API clients use the network.

To reconcile a live sample of Saarland University publications, from the
backend directory:

    uv run --env-file ../.env python scripts/compare_sources.py

The script prints UTF-8 regardless of the console code page, so its output
can be redirected to a file safely.

## Documentation

- [Milestone report: reconciliation engine and quality reporting](docs/milestone-reconciliation-engine.md),
  with every classification rule, the aggregation formulas, the results for
  20 real publications and the defect-detection experiments.
- [Milestone report: canonical data models and normalization](docs/milestone-canonical-data-models.md),
  including the investigation of four real OpenAlex/Crossref discrepancies,
  the Unicode output defect, limitations and test results.
- [Test fixtures and their provenance](backend/tests/fixtures/README.md).

## Project scope

ResearchLens is an independent educational and
portfolio project focused on reliable scholarly
data engineering and software quality assurance.