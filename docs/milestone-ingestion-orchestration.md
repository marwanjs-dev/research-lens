# Milestone report: end-to-end ingestion orchestration

Date: 20 December 2026

One service, `IngestionService` (`services/ingestion.py`), now connects the
existing parts into a complete workflow: resolve the institution in OpenAlex,
record a run, page through the works, normalise, look each DOI up in
Crossref, reconcile, run the quality checks, store through the repositories,
and return a structured report. The command line and (next milestone) the API
call the same service.

Not included: PubMed evidence during ingestion (it stays in
`scripts/compare_sources.py`), analytics, API endpoints, frontend.

## 1. Workflow

| Step | Component reused |
|---|---|
| Resolve institution by ID, or select one by name | `OpenAlexClient`, new `normalize_openalex_institution` |
| Close runs abandoned by a dead process | `IngestionRunRepository.interrupt_stale` (new) |
| Upsert institution, create run | repositories |
| Retrieve pages with cursor pagination | `OpenAlexClient.iter_pages` (now accepts a year range) |
| Normalise each record | `normalize_openalex` |
| Crossref lookup, normalisation | `CrossrefClient`, `normalize_crossref` |
| Reconcile and run quality checks | `reconcile_publication` |
| Store, detect identity conflicts | `PublicationRepository.upsert` |
| Update counters after every page, finish run | `IngestionRunRepository` |
| Quality summary of the run | `build_quality_report` |

Input (`IngestionRequest`): OpenAlex institution ID (bare or URL), first and
last publication year (at most 30 years), record limit 1 to 500. Invalid
input is rejected before anything happens. Nothing about Saarland University
is in the code; it is an argument.

Records are processed page by page (at most 100), and the run's counters are
written after each page, so a long run shows progress and a crash loses at
most one page of bookkeeping. There is no concurrency.

Retries are bounded: `RESEARCHLENS_HTTP_MAX_ATTEMPTS` (default 3, range 1 to
10) attempts per request, for HTTP 429/5xx, timeouts and network errors only,
honouring `Retry-After` up to 60 seconds. OpenAlex previously retried only on
status codes; it now retries timeouts too.

## 2. Run status: what causes what

| Status | Meaning |
|---|---|
| `completed` | retrieval finished (source exhausted, or the requested limit reached), every usable record stored, every Crossref lookup answered |
| `partially_completed` | something was stored, but retrieval or storage stopped early, **or** at least one Crossref lookup failed |
| `failed` | nothing was stored |
| `interrupted` | the process stopped without recording an end |
| `running` | in progress |

| Event | Result |
|---|---|
| Unknown institution; OpenAlex unreachable or refusing while resolving it | error raised, **no run, nothing stored** |
| Database unreachable at the start | database error raised, no run |
| OpenAlex failure on the first page (401, 403, persistent 429/5xx, timeout, malformed page) | run `failed` |
| OpenAlex failure on a later page, repeated cursor | run `partially_completed`; earlier pages stay stored |
| Crossref lookup fails after retries (5xx, 429, timeout, malformed, wrong DOI) | publication stored with status `retrieval_error`; run `partially_completed` |
| Crossref has no record (404) | answered: `not_found`; run can complete |
| Publication without DOI | `not_attempted`; run can complete |
| Invalid OpenAlex record | rejected, counted, reason kept; run can complete |
| Database failure while storing | run `partially_completed` (or `failed` if nothing stored); rest of the page counted as not stored |
| Database failure so complete that the run cannot be updated | error raised; the run stays `running` and is later closed as `interrupted` |

Rejected records and missing DOIs are facts about the source data, not
failures of the run, so they do not change the status. A failed Crossref
lookup does, because a rerun would add evidence that is currently missing.

`retrieval_stop` separates an intentional limit from an incomplete retrieval:
`limit_reached` (more exist, we stopped as asked), `exhausted`,
`source_error`, `database_error`. `available` is the total OpenAlex reports.

**Interrupted runs.** Every progress write refreshes `heartbeat_at`. Before
each new ingestion, runs still `running` whose heartbeat is older than
`RESEARCHLENS_INGESTION_STALE_AFTER_MINUTES` (default 15) are closed as
`interrupted`. Their stored publications stay; repeating the ingestion is
safe. This is deliberately minimal: there is no job queue.

## 3. Counters

Mutually exclusive: every retrieved record ends in exactly one of four.

```
retrieved = invalid + duplicates + processed + persistence_failures
```

| Counter | Definition |
|---|---|
| `record_limit` | what was requested |
| `available` | works OpenAlex reports for the request |
| `retrieved` | records taken from OpenAlex pages (never more than the limit) |
| `invalid` | not usable as a publication (no valid work ID, not an object) |
| `duplicates` | OpenAlex ID already seen earlier in this run; skipped |
| `processed` | unique publications stored |
| `persistence_failures` | usable, unique, but not stored because the database failed |

Mutually exclusive within `processed` (denominator: `processed`):

| Group | Values |
|---|---|
| Storage outcome | `inserted` + `updated` + `unchanged` |
| Crossref outcome | `retrieved` + `not_found` + `error` + `not_attempted` |
| Reconciliation status | `match` + `equivalent` + `explained_difference` + `conflict` + `missing` + `invalid` + `retrieval_error` |

Overlapping diagnostics, never to be added to the above: `normalized`
(= retrieved − invalid), `needs_review`, `identity_conflicts` (stored records
of this run that carry a conflict), and the quality issues (one record can
have several). Details kept for investigation: rejection reasons (first 200),
repeated IDs, identity conflicts, source failures with identifier and reason.

Duplicate handling changed deliberately from the persistence script: the
service does not attach batch-dependent `duplicate_*` quality issues.
Repeated IDs are counted and skipped; shared DOIs are flagged durably by the
repository. Stored content therefore no longer depends on how a batch was
composed.

## 4. Real-data demonstration (20 December 2026)

Run inside the Compose stack against the application database:

```
docker compose exec backend /app/.venv/bin/python -m researchlens_backend.cli \
    ingest --institution-id I91712215 --from-year 2025 --limit 20
```

| Run | Retrieved | Inserted | Updated | Unchanged | Crossref | Reconciliation | Status |
|---|---|---|---|---|---|---|---|
| Saarland 2025, limit 20 | 20 | 20 | 0 | 0 | 20 retrieved | 16 match, 1 equivalent, 3 conflict | completed, `limit_reached` (2957 available) |
| Same again | 20 | 0 | 0 | 20 | 20 retrieved | same | completed |
| Saarland 2025, limit 100 | 100 | 80 | 0 | 20 | 95 retrieved, 5 not found | 84 match, 3 equivalent, 8 conflict, 5 missing | completed |
| Heidelberg 2025, limit 20 | 20 | 20 | 0 | 0 | 20 retrieved | 18 match, 2 conflict | completed (9163 available) |

Database afterwards: 120 publications (120 distinct DOIs), 100 associated
with Saarland, 20 with Heidelberg, none with both, no identity conflicts, no
missing DOIs, no unknown citation counts; 95 + 20 publications hold OpenAlex
and Crossref payloads, 5 hold OpenAlex only.

Observations:

- The 20-record run gives 3 conflicts where the reconciliation milestone
  reported 1 conflict and 2 explained differences for 20 records. That run
  used PubMed evidence; ingestion does not, and without evidence a year
  difference stays an unresolved conflict. Whether these are the same 20
  works was not checked.
- These live records are **not** the golden persistence dataset. The golden
  dataset is 5 saved real records plus 15 synthetic ones and lives only in
  test databases.
- "Heidelberg University" matched 7 institutions, two with exactly that name
  (Germany and USA). The service refused to guess and listed them.
- 9 of the 20 Heidelberg records carry `no_institution_association`. The
  focused investigation below explains this warning.

### Heidelberg affiliation investigation (20 December 2026)

The saved OpenAlex list payload has exactly 100 `authorships` on each of the
nine flagged works. Neither its `authorships[].institutions` nor its
`authorships[].affiliations[].institution_ids` contains Heidelberg's
`I223822909`. The canonical author institutions match the saved payload, so
normalisation did not lose an affiliation. The query in
`ingestions/openalex.py` uses `institutions.id:I223822909`, and the repository
associates the work with the institution used for that query.

Read-only single-work OpenAlex lookups returned full author lists and found a
Heidelberg affiliation after the first 100 authors on **every** flagged work:

| Work ID | Saved authors | Full authors | Heidelberg author positions (1-based) |
|---|---:|---:|---|
| `W4399912888` | 100 | 149 | 121 |
| `W4409619668` | 100 | 846 | 474, 634 |
| `W4414090563` | 100 | 1,781 | 974, 1,334 |
| `W4414590999` | 100 | 1,377 | 844, 966 |
| `W4415091769` | 100 | 2,780 | 441, 623, 1,545, 1,642, 1,904, 2,634 |
| `W4415092550` | 100 | 2,327 | 1,382, 1,388, 1,585, 2,197 |
| `W4415092555` | 100 | 2,463 | 532, 1,353, 1,438, 1,652, 2,329 |
| `W4415620163` | 100 | 1,771 | 967, 1,326 |
| `W4416016244` | 100 | 597 | 333, 355 |

This is a **list-response truncation**, not an institutional hierarchy,
canonical normalisation, or persistence defect. The original source payload
and canonical record faithfully represent the first 100 authors. The
single-work source records justify including all nine in Heidelberg's
institutional analytics; `GET /publications?institution_id=I223822909` and
`GET /analytics/overview?institution_id=I223822909` both report 20 works.
The warning remains meaningful because a reader of the *saved* evidence
cannot verify the Heidelberg author there. The quality dashboard explains
this limitation; no association was added to the canonical authors.

OpenAlex [documents the first-100-authors limit for work lists](https://help.openalex.org/data/authorships/).
The read-only comparison is reproducible with
`scripts/investigate_heidelberg.py` using the configured API key. The nine
single-work lookups were not stored, and all 130 existing work records and
six ingestion runs were preserved.

## 5. Defect found: API key in logs

The previous milestone switched on INFO logging. `httpx` logs every request
URL at INFO, and OpenAlex takes its API key as a URL parameter. A single
`/works` request would have written the key to the container log. An
orchestration test that asserts the key never appears in logs caught it.
Fixed in `core/logging.py`: `httpx` is limited to warnings, and a filter
redacts `api_key=` and `mailto=` in any log line as a second defence. Error
descriptions stored on runs use the status code or exception type, never the
exception text. Verified live: 0 occurrences of the key in the backend logs
after 160 OpenAlex-backed records.

## 6. Tests

All orchestration tests run the real clients against scripted HTTP responses
(`tests/fake_sources.py`, httpx mock transport) and store into the real test
MongoDB. Expected numbers are derived by hand from the scripted input.

Covered: three pages retrieved in cursor order; limit versus exhaustion (four
cases); a mixed batch (missing DOI, Crossref 404, two invalid records, a
repeated record, two work IDs sharing a DOI, a year outside the request);
repeated ingestion and a changed citation count; a publication shared by two
institutions; six kinds of Crossref failure; Crossref recovering within the
retries; rerun after a Crossref outage; OpenAlex 401, 403, 429, 500 and
timeout on the first page; failure on an intermediate and on the final page;
rate limit that clears; repeated cursor; malformed page; unknown and
unresolvable institution; database failure mid-run and on the first record;
unreachable database; abandoned runs; institution search and selection; the
CLI; request validation.

`ingestions/retry.py` went from 32% to 100%, by testing behaviour: which
errors are retried, that attempts stop at the configured number and the
original error is raised, that 401/403/404 and malformed answers are not
retried, that the pause follows `Retry-After` (seconds and HTTP dates) and is
capped at 60 s.

| Suite | Result |
|---|---|
| Unit (`-m "not live and not mongodb"`) | 510 passed, 0 failed, 0 skipped |
| MongoDB integration (`-m mongodb`, server required) | 159 passed, 0 failed, 0 skipped |
| Complete offline suite | 669 passed, 98% line+branch coverage |
| Live API tests | 3 passed |
| `uv lock --check`, Ruff lint, Ruff format, mypy strict | passed |

## 7. Mutation experiments

Each defect injected alone, full suite run against the test MongoDB, source
restored and verified by SHA-256.

| Defect | Failing tests |
|---|---|
| Second pagination page skipped | 11 |
| Partially completed run reported as completed | 11 |
| Record limit ignored | 1 |
| Crossref failure recorded as "not found" | 6 |
| Raw HTTP error text (URL with API key) exposed | 11 |
| Repeated input records stored again | 2 |

## 8. Limitations

- No PubMed evidence during ingestion, so explainable year differences are
  reported as conflicts needing review.
- Ingestion is synchronous and sequential: roughly half a second per record
  with a Crossref lookup. The limit is capped at 500.
- OpenAlex returns works in its default order; a limited run is "the first N
  that OpenAlex lists", not a random or most-recent sample.
- Reconciliation results of a run are held in memory to build the quality
  summary (bounded by the 500-record cap).
- Stale-run detection is time-based; a run legitimately silent for more than
  15 minutes would be closed as interrupted.
- Work-list responses omit authors after position 100. The Heidelberg
  warning reflects that source limitation; full single-work lookups confirmed
  the affiliation on all nine investigated records.
- A page containing one malformed item is rejected as a whole.

## 9. What to understand for the interview

- **Why a run can be "partially completed".** Honesty about what happened is
  worth more than a green tick. If Crossref was down for 3 of 100 records,
  the 100 publications are stored, the 3 are marked `retrieval_error` (not
  "agreed", not "missing"), and the run says so. Running it again fills the
  gap without duplicating anything.
- **Why the limit is not an error.** "We stopped at 20 because you asked"
  (`limit_reached`, 2957 available) is a different fact from "we stopped at
  20 because OpenAlex failed" (`source_error`). The report distinguishes
  them.
- **Why counters need definitions.** Every retrieved record lands in exactly
  one of four buckets, so the numbers can be checked by addition. Diagnostic
  counts that overlap are labelled as such.
- **What the tests replace and what they do not.** Only the network is
  replaced. The clients, retry logic, pagination, normalisation,
  reconciliation and MongoDB are all real.
