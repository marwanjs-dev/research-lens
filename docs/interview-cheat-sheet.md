# ResearchLens interview cheat sheet

**One sentence:** ResearchLens ingests institutional OpenAlex work records,
compares DOI, title and publication year with Crossref, stores both source
payloads, and presents traceable analytics and quality warnings.

**Live baseline (20 December 2026):** 130 stored work records, six completed
runs, two institutions. Of the 130 records: 112 match, three equivalent, ten
conflict, five lack a Crossref match. These are first-returned source records,
not a representative or deduplicated publication census.

**Walkthrough:** Overview → Heidelberg (20 works) → Data quality (18 match,
two conflict, nine affiliation warnings) → Euclid detail and **Load evidence**
→ Ingestion history → New ingestion form (do not submit in the demo).

**Definitions:** A work ID identifies a stored record, not a confirmed unique
publication. `null` citation count is unknown; zero is known. Agreement is
not correctness. A shared record counts in each institution's view. Trend
years are publication years. Topic counts overlap. HTTP 201 only creates a
run; `run.status` determines the result.

**Heidelberg finding:** The nine flagged saved list payloads each show the
first 100 authors. Full OpenAlex single-work responses contain 149–2,780
authors and a Heidelberg-affiliated author after position 100 in every case.
Canonical author institutions match the saved payload. The institution
filter and analytics inclusion are justified; the saved-evidence warning
stays visible. See the [milestone report](milestone-ingestion-orchestration.md#heidelberg-affiliation-investigation-20-december-2026).

**Failure and security:** External calls retry bounded transient failures.
Runs can be completed, partially completed, failed or interrupted. The API
has standardized `{"error":{"code","message","details"}}` responses.
`configure_logging` suppresses HTTP request URLs and redacts keys. The live
smoke check found no configured OpenAlex key in logs, API errors or frontend
responses. The API has no authentication and is for local use.

**Files to open:** `services/ingestion.py` (`IngestionService.run`),
`reconciliation/engine.py` (`reconcile_publication`),
`repositories/publications.py` (`PublicationRepository.upsert`),
`services/analytics.py` (`AnalyticsService`), `frontend/src/main.jsx`
(`Overview`, `Quality`, `Evidence`, `Ingest`) and `frontend/src/api.js` (`api`).
Tests: `backend/tests/integration/test_api.py`,
`backend/tests/unit/test_logging.py`, `frontend/src/api.test.js`.

**Start:** `docker compose up -d --build`; then `cd frontend; npm ci; npm run dev`.
Frontend `http://127.0.0.1:5173/`; API docs `http://127.0.0.1:8000/docs`.
