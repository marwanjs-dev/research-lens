# Reading roadmap for the interview

Start with the **Essential** sequence. For each file, trace one example work record from OpenAlex through the browser. The [code walkthrough](CODE_WALKTHROUGH.md) supplies explanations and interview questions; this page is the reading order.

## Essential — one complete pipeline

1. `backend/src/researchlens_backend/services/ingestion.py`: read `IngestionService.run`, `_process_batch`, `_build_record`, and `_finish`. Explain institution resolution, page limit, counters, partial failures, and why the final run status is authoritative.
2. `backend/src/researchlens_backend/ingestions/openalex.py` and `ingestions/crossref.py`: read `OpenAlexClient.get_works`, `iter_pages`, and `CrossrefClient.get_work`. Identify the institution/year filter, cursor, and DOI lookup.
3. `backend/src/researchlens_backend/normalization/openalex.py`, `normalization/crossref.py`, and `models/publication.py`: read `normalize_openalex`, `_read_authors`, `normalize_crossref`, and `Publication`. Follow DOI, date, and unknown citation fields into the canonical model.
4. `backend/src/researchlens_backend/reconciliation/engine.py` and `reconciliation/fields.py`: read `reconcile_publication`, `compare_title`, and `compare_year`. Explain the difference between explained and unresolved discrepancies and where evidence is retained.
5. `backend/src/researchlens_backend/repositories/publications.py`: read `PublicationRepository.upsert`, `_write`, `get_evidence`, and `build_query`. Explain `_id`, atomic association updates, original versus latest source payloads, and repeated ingestion.
6. `backend/src/researchlens_backend/services/analytics.py`: read `selection`, `_citations`, `AnalyticsService.overview`, and `quality`. Recalculate 698/19 and explain why global shared works count once.
7. `backend/tests/fixtures/golden_analytics_expected.json` and `backend/tests/integration/test_analytics_service.py`: read the hand arithmetic and `test_golden_overview`, `test_institution_totals_must_not_be_added_up`, and `test_unknown_citations_are_left_out_of_every_denominator`. This is the independent verification story.
8. `backend/tests/integration/test_api.py`: read `test_complete_flow_from_search_to_analytics`. It crosses the real API and isolated MongoDB, with only external sources scripted.

## Recommended — explain the system boundary

- `backend/src/researchlens_backend/api/routes/ingestions.py`: `create_ingestion`; then `api/errors.py`: `install_error_handlers`. Know why 201 does not mean success and how `error.code/message/details` reaches the UI.
- `backend/src/researchlens_backend/repositories/ingestion_runs.py`: `create`, `record_progress`, `mark_partially_completed`, and `interrupt_stale`. Know what remains after a failure or restart.
- `backend/src/researchlens_backend/main.py` and `api/dependencies.py`: `lifespan`, `get_readiness_status`, `get_ingestion_service`. See configuration and dependency wiring.
- `backend/src/researchlens_backend/reconciliation/checks.py`: `check_publication`. Compare the nine Heidelberg warnings to [the investigation](milestone-ingestion-orchestration.md#heidelberg-affiliation-investigation-20-december-2026).
- `frontend/src/main.jsx` and `frontend/src/api.js`: `App`, `Ingest`, `Overview`, `Quality`, `Evidence`, `api`, and `fmt`. Explain dynamic institutions, truthful synchronous loading, and lazy raw evidence.
- `frontend/e2e/workflow.spec.js`: `mockApi` and four browser tests. Distinguish this mocked UI check from the real API/Mongo acceptance test.

## Optional — details after the main story

- `compose.yaml`, `Makefile`, `.github/workflows/ci.yml`: local services, commands, and CI jobs.
- `backend/src/researchlens_backend/db/indexes.py`, `db/mongodb.py`, and `core/config.py`: index setup, connection and timeout choices.
- `backend/src/researchlens_backend/core/logging.py`, `backend/tests/unit/test_logging.py`, and `backend/scripts/smoke_interview.py`: credential redaction and emitted-output checks.
- `backend/src/researchlens_backend/reconciliation/report.py` and `services/analytics.py::collaboration`: quality aggregation and collaborator ranking.
- `frontend/src/style.css`: visual presentation; useful only if asked about layout.

**Final rehearsal:** explain one stored work, its two source payloads, its field comparisons, its institution association, one statistic it contributes to, and the test that would catch a wrong statistic. Then use the [five-minute demo](demo-script.md).
