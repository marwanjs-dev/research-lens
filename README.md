# ResearchLens

An evidence-verified research intelligence platform
for institutional scholarly data ingestion,
validation, analytics, and automated testing.

## Project status

The interview-ready MVP has ingestion, Crossref verification, evidence-backed
storage, institutional analytics, an HTTP API, and a React frontend. The
frontend reads the live application database; synthetic fixtures stay in
the isolated test databases.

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
- React and Vite

## Interview startup

Shortcut from the repository root: `make dev` (or `gmake dev` on this Windows
machine). This starts Compose, installs the locked frontend dependencies, and
runs Vite in the foreground. Stop Vite with Ctrl+C; `make down` stops Compose
without deleting the live MongoDB volume. Run `make help` for all targets.

From the repository root, start the existing backend and MongoDB:

    docker compose up -d --build

In a second terminal:

    cd frontend
    npm ci
    npm run dev

- Frontend: `http://127.0.0.1:5173/`
- API: `http://127.0.0.1:8000/`
- API documentation: `http://127.0.0.1:8000/docs`

The frontend uses Vite's `/api` proxy to the local backend. The backend also
allows `http://localhost:5173` by CORS. Ingestion waits for the full backend
run, accepts at most 200 records through the API, and shows the returned
`run.status`; it does not estimate progress. The original source evidence is
loaded only after the user requests it.

Read-only demonstration check from `backend/`:

    uv run --env-file ../.env python scripts/smoke_interview.py

This verifies the existing 143 live work records, eight runs, and three
institutions without
changing them. For the presentation sequence, see
[the demo script](docs/demo-script.md) and
[the interview cheat sheet](docs/interview-cheat-sheet.md). For code study, use
[the walkthrough](docs/CODE_WALKTHROUGH.md) and
[the reading roadmap](docs/READING_ROADMAP.md).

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

Tests marked `mongodb` need a real MongoDB. They use a throwaway test server
(in-memory, reachable from this machine only), never the application
database. Start it from the repository root:

    docker compose --profile test up -d mongodb-test

Each test creates and drops its own `researchlens_test_<random>` database.
Without the test server these tests are skipped with a reason; set
`RESEARCHLENS_REQUIRE_TEST_MONGODB=1` to make a missing server a failure.

## Quality gate

From the backend directory:

    uv sync --locked
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy
    RESEARCHLENS_REQUIRE_TEST_MONGODB=1 uv run python -m pytest -m "not live" --cov

The last command needs the test MongoDB (see above). In PowerShell, set the
variable first with `$env:RESEARCHLENS_REQUIRE_TEST_MONGODB = "1"`.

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

## Storage

MongoDB holds three collections: `institutions`, `publications` and
`ingestion_runs`. The code that reads and writes them lives in
`researchlens_backend.repositories`; nothing else touches the database.

- **One shared client.** The application creates a single pooled
  `MongoClient` at startup and closes it at shutdown. `/ready` reports 503
  while the database is unreachable.
- **One document per publication**, identified by its OpenAlex work ID. The
  original source payloads, the reconciliation result and a change history
  are embedded in it, so a publication and its evidence are always written
  together.
- **Idempotent storage.** Storing the same records again changes nothing;
  storing changed records updates them and keeps the original payloads.
- **Identity is separate from association.** A publication shared by two
  institutions is stored once and lists both.
- **DOIs are not forced to be unique.** Two OpenAlex IDs with the same DOI
  are both stored and flagged as an identity conflict, never merged.
  Publications without a DOI are stored normally.

To see it work on the 20-record golden dataset (test server only):

    cd backend
    uv run python scripts/persist_golden_dataset.py experiment

MongoDB timeouts and pool size can be set with
`RESEARCHLENS_MONGODB_OPERATION_TIMEOUT_MS`,
`RESEARCHLENS_MONGODB_SERVER_SELECTION_TIMEOUT_MS`,
`RESEARCHLENS_MONGODB_CONNECT_TIMEOUT_MS` and
`RESEARCHLENS_MONGODB_MAX_POOL_SIZE`; the defaults are sensible.

## Ingestion

`IngestionService` runs the whole workflow for one institution, a range of
publication years and a record limit: resolve the institution in OpenAlex,
retrieve its works page by page, look each DOI up in Crossref, reconcile,
check quality, store, and report. With the Compose stack running:

    docker compose exec backend /app/.venv/bin/python -m researchlens_backend.cli search "Saarland University"
    docker compose exec backend /app/.venv/bin/python -m researchlens_backend.cli ingest --institution-id I91712215 --from-year 2025 --limit 20

A run ends as `completed`, `partially_completed` (something was stored but a
source or the database failed part-way, or a Crossref lookup failed) or
`failed` (nothing stored). Running the same ingestion again never creates
duplicates. Request retries are bounded by `RESEARCHLENS_HTTP_MAX_ATTEMPTS`.

## Analytics

`services/analytics.py` computes overview, yearly trends, topics, collaborating
institutions and data quality figures from the stored work records. The rules
that keep the numbers honest:

- An unknown citation count is not 0: means and medians use known counts
  only and are `null` when none is known.
- A work record is not a confirmed unique publication; records are never
  merged by DOI, and identity conflicts are reported next to every total.
- A record shared by two institutions counts for each; institutional totals
  must not be added up.
- Agreement between OpenAlex and Crossref is not accuracy, and an explained
  difference is not a conflict.

Definitions, hand-calculated golden values and live results:
[docs/milestone-analytics.md](docs/milestone-analytics.md).

## HTTP API

Start everything with `docker compose up -d --build`; the API listens on
`http://127.0.0.1:8000`, with interactive documentation at `/docs`.

    curl "http://127.0.0.1:8000/institutions/search?q=Saarland%20University"
    curl -X POST http://127.0.0.1:8000/ingestions -H "Content-Type: application/json" \
         -d '{"institution_id":"I91712215","from_year":2024,"limit":10}'
    curl "http://127.0.0.1:8000/publications?institution_id=I91712215&status=conflict"
    curl "http://127.0.0.1:8000/analytics/quality?institution_id=I91712215"

| Resource | Endpoints |
|---|---|
| Institutions | `GET /institutions/search`, `GET /institutions`, `GET /institutions/{id}` |
| Ingestion | `POST /ingestions`, `GET /ingestions`, `GET /ingestions/{run_id}` |
| Publications | `GET /publications`, `GET /publications/{id}`, `GET /publications/{id}/evidence` |
| Analytics | `GET /analytics/overview`, `/trends`, `/topics`, `/collaboration`, `/quality` |
| Service | `GET /health`, `GET /ready`, `GET /works` (legacy) |

`POST /ingestions` waits until the run has finished and returns its report;
read `run.status` to see whether it completed. Errors always have the form
`{"error": {"code", "message", "details"}}`. There is no authentication: the
API is intended for local use.

## Documentation

- [Frontend integration guide](docs/frontend-integration.md): endpoints,
  parameters, real example responses, error handling,
- [Interview guide](docs/interview-guide.md),
- [Five-minute demonstration script](docs/demo-script.md),
- [One-page interview cheat sheet](docs/interview-cheat-sheet.md),
- [Milestone report: FastAPI business endpoints](docs/milestone-api.md),

- [Milestone report: research and data quality analytics](docs/milestone-analytics.md),
- [Milestone report: ingestion orchestration](docs/milestone-ingestion-orchestration.md),
  with the status rules, every counter's definition, live results for 140
  retrieved records and the mutation experiments.
- [Milestone report: MongoDB repositories and idempotent persistence](docs/milestone-mongodb-persistence.md),
  with the document design, indexes, the identity and deduplication policy,
  the idempotency and golden dataset results, the defect experiments and an
  interview guide.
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
