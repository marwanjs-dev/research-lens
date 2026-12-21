# ResearchLens interview cheat sheet

**One sentence:** ResearchLens ingests institutional OpenAlex work records, compares DOI, title and publication year with Crossref, keeps both source payloads, and shows traceable analytics and data quality.

**Measured live database (20 December 2026):** 143 stored work records, 143 known citation counts, 0 unknown in this live sample, 41,169 total known citations; 124 match, three equivalent, 11 conflict, five missing. Three institutions, eight runs. TUM onboarding: first 20 processed → 13 inserted, seven updated shared; repeat → 20 unchanged. These are first-returned records, not a representative census or proof of 143 unique publications.

**Golden test, separate database:** 20 work records; 19 known, one unknown citation; total 698; mean 36.74; median 10. Partner has three shared known-zero records; global total remains 20. The expectation file is hand-calculated, not generated from the analytics result.

**Five-minute route:** Overview → TUM selector → Heidelberg quality (18 match, two conflict, nine affiliation warnings) → Euclid conflict and **Load evidence** → two TUM runs → golden test → analytics mutation report. See [exact timing](demo-script.md).

**Core concepts:** `null` citation count means unknown; zero is known. Agreement is not accuracy. An explained difference is not an unresolved conflict. Shared work records count in each associated institution view but once globally. Trend years are publication years. Topic counts overlap. HTTP 201 only records a run; inspect `run.status`.

**Heidelberg finding:** Nine saved list responses stop at the first 100 authors; full single-work OpenAlex responses have a Heidelberg author after author 100. Canonical metadata matches the saved list payloads. Institution-filtered retrieval and analytics inclusion are justified; the saved-evidence warning stays visible. See [the investigation](milestone-ingestion-orchestration.md#heidelberg-affiliation-investigation-20-december-2026).

**Architecture:** React/Vite → FastAPI → `IngestionService` → OpenAlex/Crossref clients → normalization/reconciliation → MongoDB repositories → `AnalyticsService` → API. `compose.yaml` uses a persistent app volume; tests use isolated Mongo. The API has standardized `error.code/message/details` responses.

**Files to explain:** `services/ingestion.py::IngestionService.run`; `reconciliation/engine.py::reconcile_publication`; `repositories/publications.py::PublicationRepository.upsert`; `services/analytics.py::selection` and `AnalyticsService.overview`; `frontend/src/main.jsx::App`, `Ingest`, `Evidence`; `frontend/src/api.js::api`, `fmt`. Test proof: `backend/tests/integration/test_api.py::test_complete_flow_from_search_to_analytics`, `test_analytics_service.py::test_golden_overview`, `backend/tests/unit/test_logging.py::test_configured_log_handler_redacts_an_actual_emitted_url`, and `frontend/e2e/workflow.spec.js`. Use the [reading roadmap](READING_ROADMAP.md).

**Quality gates:** 782 offline backend tests passed, zero failures/skips, three live tests deselected, 99% coverage. Three frontend unit tests and four mocked Playwright browser tests passed. Four analytics mutations were detected and restored. Check remote CI status before claiming it passed.

**Security and limits:** No configured keys/passwords in checked API errors, frontend responses or backend logs. No authentication, rate limiting, background queue, or production monitoring. Mongo outage business responses can take about ten seconds. Raw evidence can be large, so the UI loads it only on request.

**Start:** `make dev` (`gmake dev` on Windows), `make smoke`, `make help`. Frontend [127.0.0.1:5173](http://127.0.0.1:5173/); API [127.0.0.1:8000](http://127.0.0.1:8000/); [API docs](http://127.0.0.1:8000/docs). `make down` retains live data. [Walkthrough](CODE_WALKTHROUGH.md).

**Authorship:** The user defined requirements and acceptance criteria. Much of the backend was AI-generated with Claude; frontend and final verification were completed with Codex. Claim personal understanding and hands-on verification only for work actually reviewed and run.
