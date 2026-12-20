# Milestone: FastAPI business endpoints

Status: implemented and verified on 2026-12-20. Numbers below come from
actual runs.

## What was added

| File | Role |
|---|---|
| `backend/src/researchlens_backend/api/dependencies.py` | Shared connections, repositories, services and common query parameters |
| `api/errors.py` | One error format and the mapping from exceptions to status codes |
| `api/schemas.py` | Shapes that exist only for HTTP: `Page`, list rows, detail view, request body |
| `api/routes/institutions.py`, `ingestions.py`, `publications.py`, `analytics.py` | One router per resource |
| `main.py` | Application, lifespan, CORS, `/health`, `/ready`, legacy `/works` |

Endpoints, parameters and real example responses are in
[frontend-integration.md](frontend-integration.md).

## Decisions

- **Handlers hold no business rules.** A handler validates input, calls one
  service or repository method and returns its typed result. The ingestion
  handler calls the same `IngestionService.run` as the CLI.
- **Ingestion is synchronous.** `POST /ingestions` answers when the run has
  ended, so a "completed" status can never be returned early. The price is a
  long request; the API caps one request at 200 records
  (`RESEARCHLENS_API_MAX_INGESTION_RECORDS`). A background queue was
  deliberately not built.
- **201 with the real status in the body.** A recorded run returns 201 even
  when it ended as `partially_completed` or `failed`; the client must read
  `run.status`. Failures before a run exists return 404, 409, 422, 502 or 503.
- **One error format**, `{"error": {"code", "message", "details"}}`, also for
  validation errors and unknown paths. Messages are written by the
  application; driver and HTTP-client exception texts are never forwarded
  because they can contain connection details or the API key.
- **One selection for lists and analytics.** `GET /publications` and all
  analytics endpoints build their query with the same function.
- **Lists return light rows.** A list row carries five author names and a
  count; the full record and the evidence are separate requests.
- **No authentication.** Out of scope for this MVP and documented as a
  limitation. CORS origins are configurable.

## Changes to existing behaviour

- Unknown paths now answer with the common error format instead of FastAPI's
  `{"detail": "Not Found"}`. The existing test `test_unknown_endpoint` was
  updated accordingly.
- `/works` (legacy pass-through to OpenAlex) keeps its parameters and response.
  New: `per_page` is limited to 1–200, a missing API key gives 503 instead of
  an unhandled 500, and an OpenAlex failure gives 502. It had no tests before;
  it has eight now.
- The dependency functions moved from `main.py` to `api/dependencies.py`;
  `main` still exports them.

## Verification

Quality gate (`RESEARCHLENS_REQUIRE_TEST_MONGODB=1`):

| Check | Result |
|---|---|
| `uv lock --check` | consistent |
| `ruff check`, `ruff format --check` | clean, 91 files |
| `mypy` (strict) | no issues, 85 files |
| Offline tests | 781 passed, 0 failed, 0 skipped (245 need MongoDB, 536 do not) |
| Live tests (real OpenAlex/Crossref) | 3 passed |
| Coverage | 99 % overall; `api/routes/*`, `api/errors.py`, `api/schemas.py`, `main.py` 100 %, `api/dependencies.py` 86 % |

API tests: 80 (54 against the test MongoDB in `tests/integration/test_api.py`,
26 without a database in `tests/unit/test_api_without_database.py`). They
cover the complete flow, pagination, every filter, 25 invalid parameter
combinations, 12 invalid ingestion bodies, unknown resources, ingestion
failures, an unreachable database on every business route, the golden
analytics values over HTTP, evidence after an update, CORS and the OpenAPI
schema.

Injected defects (each applied alone, then restored):

| Defect | Failing tests |
|---|---|
| Publication list ignores `offset` | 1 |
| `total` is the page length instead of the count | 1 |
| Institution filter dropped from the publication list | 2 |
| Database error text forwarded to the client | 12 |
| Unknown publication answered with 200 instead of 404 | 1 |
| Ambiguous name silently takes the first candidate | 1 |

### Deterministic acceptance test

`test_complete_flow_from_search_to_analytics` runs against the real
application object and the test MongoDB with scripted sources: search →
ingest → run stored → institution stored → list, filter, search → detail →
evidence → analytics → repeat ingestion (0 inserted, 5 unchanged) → a new
client with new repositories sees identical data.

### Live acceptance run (Docker Compose, application database)

| Step | Result |
|---|---|
| `docker compose up -d --build backend` | started; `/health` 200, `/ready` 200 |
| `GET /institutions/search?q=Saarland University` | 200, Saarland University `I91712215` first |
| `POST /ingestions` Saarland, 2024, limit 10 | 201 in 4.6 s; completed, `limit_reached`, 2,531 available; 10 inserted; Crossref 10 retrieved; 10 match |
| Same request again | 201; 0 inserted, 10 unchanged |
| `POST /ingestions` with name "Heidelberg University" | 409 `ambiguous_institution`, 7 candidates |
| `POST /ingestions` with limit 500 | 422, `body.limit` |
| `GET /publications?institution_id=I91712215&year=2024&limit=3` | 200, total 10 |
| `GET /publications?status=conflict` | 200, total 10 |
| `GET /publications/W4398795509` | 200; title conflict: OpenAlex "Euclid: I. Overview of the Euclid mission", Crossref `<i>Euclid</i>` |
| `GET /publications/W4398795509/evidence` | 200; OpenAlex and Crossref payloads, original and latest |
| `GET /analytics/overview?institution_id=I91712215` | 110 records, 13,103 citations, mean 119.12, median 56, years 2024–2025 |
| `GET /analytics/trends` (Saarland) | 2024: 10 records, 2025: 100 records |
| `GET /analytics/quality` (Saarland) | match 94, equivalent 3, conflict 8, missing 5 |
| `docker compose restart backend` | `/ready` 200; overview and publication list byte-identical (SHA-256) before and after; stored run still readable |
| `docker compose stop mongodb` | `/publications`, `/analytics/overview`, `POST /ingestions` → 503 `database_unavailable`; `/ready` 503 |
| `docker compose start mongodb` | `/ready` 200 without restarting the backend; 130 records, same overview hash |
| CORS | header for `http://localhost:5173`, none for another origin |
| Secrets | 0 occurrences of the API key or the database password in 78 backend log lines and in all saved responses |

The database now holds 130 work records (110 Saarland, 20 Heidelberg), two
institutions and six completed runs.

Sample commands:

```bash
curl "http://127.0.0.1:8000/institutions/search?q=Saarland%20University"
curl -X POST http://127.0.0.1:8000/ingestions -H "Content-Type: application/json" \
     -d '{"institution_id":"I91712215","from_year":2024,"limit":10}'
curl "http://127.0.0.1:8000/publications?institution_id=I91712215&status=conflict"
curl "http://127.0.0.1:8000/publications/W4398795509/evidence"
curl "http://127.0.0.1:8000/analytics/quality?institution_id=I91712215"
```

## Known defects and limitations

- With MongoDB down, a business endpoint needs about 10 seconds to answer 503
  (the database operation timeout); `/ready` answers in 3. Measured: 10.3 s.
- The evidence response of a paper with thousands of authors is large
  (1.3 MB measured).
- A run interrupted by a server restart stays "running" until the next
  ingestion starts and marks it "interrupted" (after 15 minutes without
  progress).
- No authentication, no rate limiting, no cancellation, no progress updates.
- Simultaneous ingestions of the same institution are not prevented. Storage
  is idempotent, so they do not corrupt data, but this was not tested under
  real concurrency.
- Nine of the 20 Heidelberg records carry `no_institution_association`; the
  cause has not been investigated.
- Not verified: behaviour under load, and the frontend's use of the API (no
  frontend exists yet).
