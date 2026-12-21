# ResearchLens code walkthrough

Read this alongside [the interview guide](interview-guide.md). Paths below are relative to the repository root. The live application database and the synthetic golden test database are separate. “Work record” means an OpenAlex ID stored in MongoDB; it does not assert that every ID is a unique scholarly publication.

## Module 1 — Repository architecture

**Intuition.** An API request or CLI command enters the same ingestion service. The service calls source clients, normalization, reconciliation, and repositories. Analytics reads stored records; React calls the API. `compose.yaml` starts the API and persistent MongoDB; `mongodb-test` is an isolated, memory-backed test service. `frontend/vite.config.js` proxies `/api` during local development.

**Code to read.** `backend/src/researchlens_backend/main.py` has `lifespan`, `app`, `/health`, and `/ready`. `api/dependencies.py` has `get_ingestion_service` and `get_analytics`. `core/config.py` has `Settings`. `cli.py` has `main`. Frontend entry is `frontend/src/main.jsx` (`App`). The dependency wiring is intentionally explicit:

```python
app.include_router(institutions.router)
app.include_router(ingestions.router)
app.include_router(publications.router)
app.include_router(analytics.router)
```

**Input → output.** `GET /health` checks the HTTP process; `GET /ready` checks MongoDB and returns ready or 503. `make dev` starts Compose and Vite. `make down` retains the application volume. Separating layers lets the FastAPI route and CLI reuse `IngestionService.run`.

**Failure and proof.** The API can start while MongoDB is down; readiness then fails. `backend/tests/integration/test_readiness_api.py` and `tests/unit/test_api_without_database.py` cover this. `compose.yaml` uses a health check and a persistent `mongodb_data` volume. **Interview question:** “Where is the business logic?” In `services/`, with HTTP and CLI as adapters.

## Module 2 — Data acquisition

**Intuition.** OpenAlex selects candidate works for an institution and publication year. Crossref supplies an independent DOI lookup. Both clients use shared HTTPX clients created by `main.lifespan` and bounded Tenacity retries.

**Code to read.** `ingestions/openalex.py` (`OpenAlexClient.search_institutions`, `get_institution`, `get_works`, `iter_pages`); `ingestions/crossref.py` (`CrossrefClient.get_work`); `ingestions/models.py` (`OpenAlexWorksPage`, `CrossrefWorkResponse`); `ingestions/retry.py` (`is_retryable`, `retry_wait`). A works request includes:

```python
"filter": f"institutions.id:{institution_id},publication_year:{years}",
"per_page": per_page,
"cursor": cursor,
```

**Input → output.** Institution `I62916508`, year 2025, limit 20 yields up to 20 OpenAlex list records. `iter_pages` follows `meta.next_cursor` and rejects a repeated cursor. `get_works` validates the page with Pydantic. A DOI such as `10.1234/example` is looked up in Crossref and the response is validated before normalization.

**Why, failure, proof.** Explicit institution IDs avoid ambiguous name selection. Retries cover timeouts, network errors, 429 and 5xx, including `Retry-After`, but permanent failures propagate into a failed or partial run. OpenAlex list payloads can truncate authorships; that matters for the Heidelberg warnings. Tests: `tests/unit/test_openalex.py`, `test_crossref.py`, `test_retry.py`, and `tests/integration/test_ingestion_service.py::test_multiple_pages_are_retrieved_enriched_and_stored`. **Question:** “Why a cursor?” OpenAlex pagination can exceed one page; the cursor and repeated-cursor guard prevent silent loss or loops.

## Module 3 — Data preparation

**Intuition.** Source formats differ. Canonical Pydantic models give the rest of the system stable types while retaining raw source payloads for audit. Missing citation count remains `None`; known zero remains `0`.

**Code to read.** `models/publication.py` (`CanonicalModel`, `Publication`, `Author`, `Institution`, `DataIssue`), `models/partial_date.py` (`PartialDate`), `models/crossref.py` (`CrossrefMetadata`), `validation/identifiers.py` (`normalize_doi`), `normalization/openalex.py` (`normalize_openalex`, `_read_authors`, `_read_institutions`), `normalization/crossref.py` (`normalize_crossref`), and `normalization/_values.py` (`read_int`, `build_partial_date`). One key distinction:

```python
known = [count for count in all_counts if count is not None]
```

**Input → output.** DOI URL `https://doi.org/10.1234/Example` becomes a normalized DOI; absent citation data becomes `None`, while source value `0` stays zero. Publication dates can have year only or full year-month-day precision. Invalid fields become data issues or rejected records according to the normalization rule.

**Why, failure, proof.** Normalization makes comparisons possible without overwriting original evidence. Malformed input can raise `NormalizationError`; the ingestion service records a rejection and continues. Tests: `tests/unit/test_normalize_openalex.py`, `test_normalize_crossref.py`, `test_identifiers.py`, and `test_models.py`. **Question:** “Why Pydantic?” It validates boundary data and gives explicit, serializable contracts to the service, repositories, and API.

## Module 4 — Reconciliation and verification

**Intuition.** Reconciliation compares DOI, title, and year field by field. It classifies evidence as match, equivalent, explained difference, conflict, missing, invalid, or retrieval error. Agreement is source agreement, not factual accuracy.

**Code to read.** `reconciliation/fields.py` (`compare_doi`, `compare_title`, `compare_year`, `_date_evidence`), `reconciliation/engine.py` (`reconcile_publication`, `overall_status`, `flag_duplicates`), `reconciliation/checks.py` (`check_publication`, `check_crossref`), `reconciliation/models.py` (`FieldComparison`, `Evidence`, `ReconciliationResult`), `reconciliation/report.py` (`build_quality_report`). The engine’s output includes per-field decisions:

```python
result = reconcile_publication(publication, retrieval, crossref, scope=scope)
# result.fields preserve classifications, reasons, and supporting evidence
```

**Input → output.** An online 2024 date and print 2025 date may be an `explained_difference` when source date evidence supports both. A substantially different title can be `conflict`. A missing Crossref DOI is not called agreement. The current Euclid record shows a title conflict; the detail page displays both titles and the reason.

**Why, failure, proof.** Source dependencies are tracked so a missing Crossref response yields retrieval or missing status instead of a false match. `tests/unit/test_reconciliation_fields.py`, `test_reconciliation_engine.py`, and `test_quality_checks.py` exercise explanations, conflicts, and source failure. **Question:** “Why keep the explanation?” The status alone cannot tell an interviewer whether a difference is benign or unresolved.

## Module 5 — Database persistence

**Intuition.** MongoDB stores one document per OpenAlex work ID. A document can belong to several onboarded institutions. The repository pattern confines database operations and keeps original payloads separate from latest payloads.

**Code to read.** `db/indexes.py` (`ensure_indexes`), `repositories/publications.py` (`PublicationRepository.upsert`, `_write`, `get_evidence`, `build_query`), `repositories/models.py` (`SourceRecord`, `StoredPublication`, `PublicationEvidence`, `PublicationVersion`), `repositories/institutions.py` (`InstitutionRepository`), and `repositories/ingestion_runs.py` (`IngestionRunRepository`). The atomic association update is:

```python
"$addToSet": {"institution_ids": institution_id},
"$setOnInsert": {"original_sources": sources},
```

**Input → output.** Upserting `W1` for institution A inserts it; repeating identical content for A reports `unchanged`; seeing it for B adds B to the same record and reports `updated`. Changed content updates `sources` while `original_sources` stays from the first insert. History is capped at 50 versions. Same DOI across different work IDs is flagged as an identity conflict rather than silently merged.

**Why, failure, proof.** `_id` and indexes enforce identity, and `find_one_and_update` avoids a read-then-write race for each step. A duplicate-key race is retried once. Full evidence is excluded from list/detail queries and loaded by `get_evidence`. `tests/integration/test_persistence.py::test_golden_dataset_is_stored_as_designed`, `test_updated_citations_remain_traceable_to_the_original_evidence`, and `test_shared_doi_in_the_golden_dataset_is_kept_apart_and_flagged` verify this. **Question:** “Why not deduplicate on DOI?” A DOI collision is evidence to review, not proof that two OpenAlex IDs refer to one publication.

## Module 6 — Ingestion orchestration

**Intuition.** `IngestionService.run` resolves an institution, records a run, retrieves pages, normalizes each item, enriches by DOI, reconciles, persists, and finalizes counters. `build_ingestion_service` and `api/dependencies.py::get_ingestion_service` assemble its dependencies.

**Code to read.** `services/ingestion.py` (`IngestionRequest`, `IngestionService.run`, `_process_batch`, `_build_record`, `_lookup_crossref`, `_finish`); `repositories/ingestion_runs.py` (`create`, `record_progress`, `mark_completed`, `mark_partially_completed`, `mark_failed`, `interrupt_stale`). In `run` the page limit is explicit:

```python
batch = page.results[:remaining]
remaining -= len(batch)
progress, database_error = self._process_batch(batch, request, run.run_id, seen, stored, results)
```

**Input → output.** `{institution_id: I62916508, from_year: 2025, limit: 20}` creates a run with retrieved, processed, inserted, updated and unchanged counts. The real first TUM run processed 20, inserted 13, updated 7 shared records. Repeating it processed 20, inserted 0, updated 0, unchanged 20.

**Why, failure, proof.** First-page source failure yields `failed`; a later failure can yield `partially_completed` with stored earlier pages. Crossref failure retains the OpenAlex record and marks verification incomplete. Stale running runs are marked interrupted on a later ingestion; there is no background job. Tests: `tests/integration/test_ingestion_service.py::test_failure_on_a_later_page_keeps_earlier_pages_and_is_partial`, `test_repeated_ingestion_changes_nothing_then_updates_what_changed`, and `test_run_abandoned_by_a_dead_process_is_marked_interrupted`. **Question:** “What does 201 mean?” Only that a run was created; inspect `run.status`.

## Module 7 — Analytics

**Intuition.** All statistics for a request use `selection(filters)`, which calls the repository’s `build_query`. Counts describe stored work records. Global totals count a shared record once; each institution view includes its associations.

**Code to read.** `services/analytics.py` (`AnalyticsFilter`, `selection`, `_citations`, `AnalyticsService.overview`, `trends`, `topics`, `collaboration`, `quality`). The citation denominator comes from known values:

```python
known = [count for count in all_counts if count is not None]
citations = _citations(known, len(all_counts) - len(known))
```

**Input → output.** The separate golden dataset has 20 work records, 19 known citation counts, one unknown, total 698, mean `698/19 = 36.736842…`, median 10. Its partner institution has three shared records with known zero counts; global total is still 20. Trend years mean *publication years*, not when citations arrived. Topic counts overlap. Collaboration counts shared work records. Quality reports reconciliation and missing-data denominators, unresolved conflicts, and identity warnings.

**Why, failure, proof.** Missing counts are excluded from mean and median. An empty set returns null citation statistics, not zero. Hand-calculated expected values live in `tests/fixtures/golden_analytics_expected.json`; `tests/integration/test_analytics_service.py::test_golden_overview`, `test_institution_totals_must_not_be_added_up`, `test_unknown_citations_are_left_out_of_every_denominator`, and `test_golden_quality` compare implementation to that file. Four documented injected-defect experiments are in `docs/milestone-analytics.md`. **Question:** “How independent are the expectations?” They were written from the fixture design and hand arithmetic, rather than generated by the analytics code.

## Module 8 — API and frontend

**Intuition.** FastAPI exposes institution search/list, ingestion, work list/detail/evidence, analytics, health, and readiness. React keeps page, institution, and selected work in `App` state; `useResource` fetches current endpoints. The institution selector is populated by `GET /institutions` from MongoDB.

**Code to read.** `api/routes/ingestions.py` (`create_ingestion`), `api/routes/publications.py` (`list_publications`, `get_publication`, `get_publication_evidence`), `api/routes/analytics.py`, `api/schemas.py` (`IngestionCreate`, `PublicationDetail`), `api/errors.py` (`install_error_handlers`). Frontend `src/api.js` (`api`, `fmt`, `runOutcome`) and `src/main.jsx` (`App`, `Overview`, `Quality`, `Publications`, `PublicationDetail`, `Evidence`, `Runs`, `Ingest`). Example error contract:

```json
{"error":{"code":"invalid_request","message":"The request is not valid.","details":[]}}
```

**Input → output.** `POST /ingestions` returns 201 after the synchronous service completes, with `run.status` of completed, partially completed, or failed. The form disables repeat submission and says it is waiting, without a guessed percentage. `Evidence` requests the potentially large `/evidence` payload only after **Load evidence**; raw JSON uses closed `<details>` elements. `fmt(null)` shows “Unknown”; `fmt(0)` shows “0”.

**Why, failure, proof.** Explicit API errors prevent raw exception text from reaching users. The Vite proxy makes local frontend calls same-origin. `tests/integration/test_api.py::test_complete_flow_from_search_to_analytics` covers real FastAPI plus isolated Mongo and scripted sources. `frontend/src/api.test.js` checks error parsing and unknown values; `frontend/e2e/workflow.spec.js` exercises the browser with mocked API responses. **Question:** “Are browser tests full stack?” No; the backend acceptance test covers the real API and MongoDB boundary, while Playwright deterministically checks rendering and interactions.

## Module 9 — Testing and independent verification

**Intuition.** Unit tests isolate normalization, retries and reconciliation. Mongo integration tests run against the throwaway `mongodb-test` service, creating a random test database for each test. The complete API acceptance test substitutes only external OpenAlex and Crossref with scripted `FakeSources`.

**Code to read.** `backend/tests/conftest.py` (`database`, `golden_database`), `backend/tests/fake_sources.py` (`FakeSources`), `backend/tests/integration/test_api.py` (`test_complete_flow_from_search_to_analytics`, `test_golden_analytics_through_the_api`), `backend/tests/integration/test_analytics_service.py`, `backend/tests/fixtures/golden_analytics_expected.json`, `frontend/e2e/workflow.spec.js` (`mockApi`), `.github/workflows/ci.yml`. The offline gate is:

```text
RESEARCHLENS_REQUIRE_TEST_MONGODB=1
uv run python -m pytest -m "not live" --cov
```

**Input → output.** The latest local gate selected 782 backend tests: 782 passed, zero failed, zero skipped; three live tests were deselected; total coverage was 99%. Frontend: three Node unit tests and four Playwright tests passed. Golden values were 20/19/1/698/36.74/10 as expected. CI has separate backend, frontend and isolated Compose jobs; its actual remote status must be checked before saying it passed.

**Why, failure, proof.** Fake source responses make failures reproducible while real Mongo operations catch persistence and query mistakes. `docs/milestone-analytics.md` records four injected defects (unknown denominator, shared global count, ignored institution trend filter, explained difference counted as unresolved), each detected and restored. `tests/unit/test_logging.py::test_configured_log_handler_redacts_an_actual_emitted_url` checks the actual logging handler. **Question:** “What does coverage prove?” Executed paths, not correctness; hand expectations, integration tests, and deliberate defects give stronger evidence.

## Module 10 — Production readiness and limits

**Intuition.** This is an interview-ready local MVP, not a multi-tenant production service. The API has no authentication or rate limiting. There is no institutional user isolation or background ingestion queue.

**Code to read.** `core/config.py` (`Settings`), `core/logging.py` (`RedactSecrets`, `configure_logging`), `db/mongodb.py` (`create_client`, `check_mongodb`), `main.py` (`lifespan`, `get_readiness_status`), `compose.yaml`, `backend/.dockerignore`, `.gitignore`, `backend/scripts/smoke_interview.py`. Logging avoids secret URLs and redacts keys; the smoke script checks configured keys/passwords against API, frontend, and logs.

```python
except PyMongoError as exc:
    logger.warning("mongodb_indexes_not_ensured error=%s", type(exc).__name__)
```

**Input → output.** A database outage makes `/ready` return 503; existing failure tests verify business endpoints report standardized `database_unavailable` errors. The application recovers when MongoDB returns. The live Compose volume persisted 143 records, eight runs, and three institutions through a backend restart. The dedicated test MongoDB has no application data.

**Why, failure, proof.** The default database operation timeout makes business endpoints take about ten seconds to report a Mongo outage; shortening it globally could change legitimate ingestion operations, so it remains a documented limitation. Also missing: HTTPS termination, per-user permissions, monitoring/alerts, load and concurrent-ingestion validation, governance policy for retaining raw source data. The 200-record synchronous limit prevents unbounded requests but large runs can still take minutes. Relevant tests: `tests/integration/test_readiness_api.py`, `tests/unit/test_api_without_database.py`, `tests/unit/test_logging.py`; live check: `make smoke`. **Question:** “What would you productionize first?” Authentication and isolation, background jobs with observable progress, operational monitoring, and a tested retention policy.
