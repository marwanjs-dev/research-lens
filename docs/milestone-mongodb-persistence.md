# Milestone report: MongoDB repositories and idempotent publication persistence

Date: 20 December 2026

ResearchLens can now store what the earlier milestones produce: institutions,
normalised publications, the original source payloads they came from, the
reconciliation result, and a record of every ingestion run. Storing the same
records twice leaves the database unchanged; storing changed records updates
them while keeping the original evidence.

Not in this milestone: fetching records from OpenAlex/Crossref as part of an
ingestion job, API endpoints on top of the repositories, analytics, frontend.

## 1. Previous milestone audit

| Check | Result |
|---|---|
| Branch / remote | `main`, in sync with `origin/main` at `3481dfe` |
| Earlier milestones pushed | yes (`7be7fe6` models, `3481dfe` reconciliation) |
| Baseline quality gate | passed: 441 tests, 96% coverage, Ruff, format, mypy clean |
| Running stack | backend and MongoDB healthy, `/ready` 200 |

Problems found that affected persistence, and what was done:

| Problem | Resolution |
|---|---|
| `check_mongodb()` opened a new client (and connection pool) on every `/ready` call and never closed it | replaced by one managed client (section 2) |
| `check_mongodb()` caught only `ConnectionFailure`; an authentication error would have produced an HTTP 500 | now catches every driver error and reports "not ready" |
| `db/__inti__.py` was a misspelled `__init__.py` | renamed |
| The application account has `readWrite` on the application database only, and MongoDB's port is not published to the host | tests cannot (and must not) use it; a separate throwaway test server was added (section 9) |

An untracked stray file in the repository root (output of a mistyped Git
command) is still there, untouched and uncommitted.

## 2. Connection lifecycle

`db/mongodb.py` builds **one** `MongoClient` per process from validated
settings. `main.py` creates it in the FastAPI lifespan, stores it on
`app.state`, and closes it on shutdown. `MongoClient` is thread-safe and owns
a connection pool, so every request reuses pooled connections instead of
opening new ones. The application stays synchronous, like the rest of the
code base.

| Setting (`RESEARCHLENS_…`) | Default | Meaning |
|---|---|---|
| `MONGODB_OPERATION_TIMEOUT_MS` | 10000 | upper bound for one whole operation |
| `MONGODB_SERVER_SELECTION_TIMEOUT_MS` | 3000 | budget of the readiness ping |
| `MONGODB_CONNECT_TIMEOUT_MS` | 3000 | TCP connect timeout |
| `MONGODB_MAX_POOL_SIZE` | 20 | pooled connections |

Zero or negative values are rejected at startup.

- **Startup without a database.** Creating a client does not connect. If
  MongoDB is down, the application still starts, logs
  `mongodb_indexes_not_ensured`, and `/ready` answers 503 until the database
  is back. Verified in Docker: with MongoDB stopped, `/ready` returned 503 in
  3.0 s and `/health` stayed 200; after MongoDB restarted, the same process
  and the same client returned 200 again.
- **A defect found by that Docker check.** The first version took 10.4 s to
  answer 503: when an operation timeout is set, PyMongo spends that whole
  timeout looking for a server and ignores the shorter server-selection
  timeout. The readiness ping now runs under its own short budget.
- **Credentials.** They are passed as separate options, never as a connection
  string, and the password is a `SecretStr`. Logs contain only the exception
  type (`mongodb_ping_failed error=ServerSelectionTimeoutError`). The
  application still uses the restricted account; it created its own indexes
  with it.
- **Injectable.** Repositories take a `Database` in their constructor.
  `get_database_dependency` provides it to future endpoints; tests pass a
  test database.

## 3. Document design

Three collections. A separate collection for every model was deliberately
avoided.

| Collection | `_id` | Holds |
|---|---|---|
| `institutions` | OpenAlex institution ID | name, ROR, country code, timestamps |
| `publications` | OpenAlex work ID | canonical metadata, institution associations, reconciliation result, source payloads, identity conflicts, change history |
| `ingestion_runs` | random run ID | request, status, counters, duplicates, conflicts, source failures |

A publication document, abbreviated:

```
{
  _id: "W4417078037",
  publication: { openalex_id, doi: "10.1056/nejmoa2515458", title,
                 publication_year: 2025, publication_date: {year, month, day},
                 citation_count: 107, authors: [...], topics: [...], ... },
  institution_ids: ["I91712215"],
  reconciliation: { status: "explained_difference", needs_review: false,
                    crossref: {...}, crossref_metadata: {...},
                    fields: [...], issues: [...] },
  sources:          [ {source: "openalex", record_id, retrieved_at, sha256, raw}, ... ],
  original_sources: [ ...same shape, written once... ],
  external_evidence: [ {source: "pubmed", electronic_date, issue_date, ...} ],
  identity_conflicts: [],
  history: [ {recorded_at, run_id, content_hash, doi, citation_count,
              reconciliation_status} ],
  content_hash, created_at, updated_at, last_seen_at, first_run_id, last_run_id
}
```

### Embedding versus referencing

- **Evidence and reconciliation are embedded in the publication.** They are
  always read together with their publication and never on their own. More
  importantly, a single-document write in MongoDB is atomic, and this
  deployment is a standalone server without multi-document transactions.
  Embedding means a publication, its evidence and its reconciliation result
  can never be half-written or disagree with each other. Lists and lookups
  exclude the large fields with a projection, so they stay cheap.
- **Institutions are referenced** by ID in `institution_ids`. One institution
  belongs to thousands of publications, and one publication to several
  institutions; copying institution details into each publication would have
  to be kept consistent by hand.
- **Ingestion runs are their own collection.** They have their own lifecycle
  and are queried by institution and time, independent of any publication.

Cost of embedding: a document may not exceed 16 MB. The largest real record
here is about 73 KB of OpenAlex JSON; the change history is capped at 50
entries. If source payloads grow much larger, they should move to their own
collection (section 13).

### Serialisation

| Concern | Handling |
|---|---|
| `ObjectId` | not used: every `_id` is a meaningful string, so nothing database-specific can leak to API consumers. Repositories return typed models without `_id` |
| Timestamps | timezone-aware UTC, millisecond precision; the client returns aware datetimes |
| Enumerations | stored as their string values; validated again on read |
| Nested models | stored through Pydantic's JSON dump; rebuilt through strict validation |
| Optional fields | stored as explicit `null`, never dropped |
| Missing vs zero citations | `null` vs `0`; tested on the raw stored document |
| Partial dates | `{year, month, day}` with `null` for unknown parts; a month-precision date stays month-precision |
| Unicode | stored unchanged (tested with Latin, CJK, Arabic, emoji, combining characters) |
| Original payloads | stored as canonical JSON **text** with a SHA-256. MongoDB restricts field names, and API payloads contain keys it may reject (`"$5"`, `"e.g."` in OpenAlex abstract indexes). Text is byte-exact evidence |

## 4. Repositories

Three small classes, each taking a database; no generic repository framework.

| Repository | Operations |
|---|---|
| `InstitutionRepository` | `upsert`, `get`, `list_institutions` |
| `PublicationRepository` | `upsert`, `get`, `find_by_doi`, `list_publications` (filter by institution, year, reconciliation status; paginated), `count` (same filters), `get_evidence`, `identity_conflicts` |
| `IngestionRunRepository` | `create`, `record_progress`, `mark_completed`, `mark_partially_completed`, `mark_failed`, `get`, `list_runs` |

`store_batch` (in `repositories/persistence.py`) stores one prepared batch as
one ingestion run. It is the storage half of ingestion only.

Listing and counting build their query with the same function, so a count
always matches the list it describes. Pages are ordered by OpenAlex ID, which
is unique, so the order is stable.

## 5. Index definitions

| Collection | Index | Unique | Serves |
|---|---|---|---|
| `publications` | `_id` (OpenAlex work ID) | yes | identity, upsert, lookup by ID |
| `publications` | `doi_lookup`: `publication.doi`, partial | **no** | lookup by DOI, conflict detection |
| `publications` | `institution_year`: `institution_ids`, `publication.publication_year` | no | institution, and institution + year |
| `publications` | `year`: `publication.publication_year` | no | year across institutions |
| `publications` | `reconciliation_status`: `reconciliation.status` | no | "show every conflict" |
| `institutions` | `_id` (OpenAlex institution ID) | yes | identity |
| `ingestion_runs` | `_id` (run ID) | yes | identity |
| `ingestion_runs` | `institution_history`: `institution_id`, `started_at` descending | no | run history of an institution |

Because the identifiers are the `_id`, MongoDB's built-in unique index
enforces identity and no second unique index is needed. A test asks MongoDB
for the query plan of each filter and checks that the intended index is used.

**A defect found by that test.** The DOI index was first written as a partial
index on `{"$type": "string"}`. It was created without complaint and never
used: MongoDB cannot prove that an equality query on a DOI satisfies that
filter, so DOI lookups scanned the whole collection. Written as
`{"$gt": ""}` (true for every DOI, false for `null`) it is used.

## 6. Deduplication and identity policy

1. **A publication is identified by its OpenAlex work ID**, stored as `_id`.
   The database itself refuses a second document for the same work.
2. **Identity is not association.** Which institutions a publication belongs
   to is a set on the one publication document, changed only with
   `$addToSet`. A paper by Saarland and Heidelberg is one publication with
   two associations, and an update that arrives through one institution
   cannot remove the other.
3. **DOIs are normalised** to lowercase bare form before storage, so
   `https://doi.org/10.5555/ABC`, `doi:10.5555/abc` and `10.5555/abc` are the
   same DOI.
4. **The DOI is not unique in the database.** OpenAlex sometimes holds two
   work IDs for one DOI. A unique index would force a choice between
   rejecting the second record (losing data) and merging the two (guessing).
   Instead both are stored, and each gets an `identity_conflicts` entry
   naming the other (`shared_doi`). `find_by_doi` then returns both. They are
   never merged; a person decides.
5. **A known work ID arriving with a different DOI** is stored as an update
   and recorded as a `doi_changed` conflict with the previous DOI.
6. **Publications without a DOI** are stored normally. The DOI index is
   partial and non-unique, so any number of them can coexist.
7. **No check-then-insert.** Storing is: (a) one atomic update that matches
   only if exactly this content is already stored; otherwise (b) one atomic
   upsert. Conflicts are looked for *after* the write, so of two simultaneous
   writers at least the later one sees the other. If two writers insert the
   same new publication at the same moment, the unique `_id` lets one win and
   the other repeats its upsert as an update.

## 7. Idempotency experiment

`uv run python scripts/persist_golden_dataset.py experiment`, against the
test server, actual output:

| Ingestion | Retrieved | Processed | Inserted | Updated | Unchanged | Duplicate inputs | Rejected | Identity conflicts | Stored after |
|---|---|---|---|---|---|---|---|---|---|
| 1 first ingestion | 20 | 20 | 20 | 0 | 0 | 0 | 0 | 2 | **20** |
| 2 same records again | 20 | 20 | 0 | 0 | 20 | 0 | 0 | 2 | **20** |
| 3 seven citation counts changed | 20 | 20 | 0 | 7 | 13 | 0 | 0 | 2 | **20** |
| 4 partner institution, 3 shared | 3 | 3 | 0 | 3 | 0 | 0 | 0 | 0 | **20** |
| 5 one duplicate, one invalid | 5 | 3 | 0 | 1 | 2 | 1 | 1 | 0 | **20** |

For every run, retrieved = processed + duplicates + rejected, and
processed = inserted + updated + unchanged. "Identity conflicts" counts the
publications of the batch that carry a conflict.

- Run 2 changed nothing except `last_seen_at` and `last_run_id`.
- Run 3: the seven changed records show the new count; their history holds
  both counts (for example 164 then 167); `original_sources` still holds the
  payload first received (164); the thirteen others have
  `updated_at == created_at`.
- Run 4: no new publications; three publications now have two associations.
- Run 5: the record that arrived twice was stored once. It counts as
  "updated" because the reconciliation engine attached a
  `duplicate_openalex_id` quality issue to it, and that issue is kept.

## 8. Golden dataset persistence

The dataset is 20 publications built only from saved fixtures: the 5 real
OpenAlex/Crossref/PubMed records of the earlier milestones and 15 synthetic
variations, each covering one case (zero citations, unknown citations, no
DOI, DOI unknown to Crossref, two work IDs sharing one DOI in different
notations). Expected values were written by hand in
`tests/fixtures/golden_persistence_expected.json` from the dataset's design
and the curated files of the earlier milestones, not from program output.

| Property | Expected | Stored |
|---|---|---|
| Publications / unique OpenAlex IDs | 20 / 20 | 20 / 20 |
| With DOI / without DOI / distinct DOIs | 18 / 2 / 17 | 18 / 2 / 17 |
| Citation count unknown / zero | 1 / 4 | 1 / 4 |
| Year 2024 / 2025 | 4 / 16 | 4 / 16 |
| match / equivalent / explained / conflict / missing | 9 / 1 / 6 / 1 / 3 | 9 / 1 / 6 / 1 / 3 |
| Needs review | W4416221185 | W4416221185 |
| Shared-DOI pair kept apart and flagged | W1000000014, W1000000015 | both |
| Records with PubMed evidence | 2 (NEJM, JACC) | 2 |

For each real record the test also checks that the stored publication equals
an independent normalisation of the saved API record, that the stored
OpenAlex and Crossref payloads equal the fixtures exactly, and that the
stored reconciliation result equals the outcome curated in the previous
milestone.

**Persistence across container recreation.** Two checks, neither touching
application data:

1. The golden dataset was stored in a throwaway MongoDB container with a
   named volume. The container was removed and a new one started on the same
   volume: 20 publications, identical SHA-256 fingerprint over every stored
   publication and its evidence
   (`a91bcafe…e3a38b` before and after). Container and volume were then
   deleted.
2. The real stack's `backend` and `mongodb` containers were recreated
   (`docker compose up -d --force-recreate`) without deleting
   `researchlens_mongodb_data`. Collections, document counts (including a
   pre-existing `smoke_test` document) and indexes were identical before and
   after, and the application account still authenticated.

## 9. Database testing methodology

- **Real MongoDB.** 106 tests run against a real server, because the
  properties under test (uniqueness, atomic upsert, `$addToSet`, index use,
  concurrent writers) are enforced by MongoDB, not by Python.
- **Isolation.** `compose.yaml` has a `mongodb-test` service under the `test`
  profile: in-memory storage, no volume, published on `127.0.0.1:27018`
  only. It is a different server from the application's, whose port is not
  published at all. Each test creates its own database
  `researchlens_test_<random>` and drops it afterwards; the name prefix is
  asserted before dropping. After the full suite the test server holds no
  leftover databases.
- **No silent skipping.** Without the test server these tests are skipped
  with an explicit reason. With `RESEARCHLENS_REQUIRE_TEST_MONGODB=1`, used
  for the quality gate, a missing server is a failure.
- **No network.** Nothing depends on live OpenAlex or Crossref requests.
- **Deterministic time.** Repositories take a clock; tests use one that
  advances a minute per reading, so timestamps can be asserted exactly.
- **Concurrency.** Eight threads store the same new publication for eight
  institutions at once: one document, one "inserted", eight associations.
  Two threads store two work IDs with the same DOI at once, ten rounds: both
  flagged every time.
- **Failures.** Unreachable database (connection refused), duplicate-key
  errors, an insert race lost once, driver errors that must not be
  swallowed, a batch interrupted half-way, a run that cannot be finalised.

## 10. Quality gate

All run on 20 December 2026 from `backend/`.

| Check | Result |
|---|---|
| `uv lock --check`, `uv sync --locked` | passed |
| `uv run ruff check .` | passed |
| `uv run ruff format --check .` | passed (70 files) |
| `uv run mypy` (strict) | passed (64 files) |
| Unit suite (`-m "not live and not mongodb"`) | 459 passed |
| MongoDB integration tests (`-m mongodb`) | 106 passed |
| Complete offline suite with coverage | 565 passed, **98%** line+branch |
| Live API tests (`-m live`) | 3 passed |
| Docker Compose smoke tests | passed (section 12) |

Coverage of everything added in this milestone (`db/`, `repositories/`) is
100% line and branch. Not covered: `ingestions/retry.py` 32% and the `/works`
endpoint in `main.py` (both older code). No quality configuration was
weakened; the only configuration change is the new `mongodb` pytest marker.

## 11. Deliberate defect experiments

Each defect was injected alone into the source, the complete suite was run
against the real test MongoDB, and the source was restored (verified by
SHA-256). Never run against the application database.

| # | Injected defect | Failing tests | One of the detecting tests |
|---|---|---|---|
| 1 | Atomic upsert replaced by an unconditional insert | 20 | `test_equivalent_doi_notations_are_one_identity` |
| 2 | An update overwrites the institution associations | 3 | `test_update_for_one_institution_keeps_the_other_association` |
| 3a | Unknown citation count stored as 0 | 3 | `test_unknown_and_zero_citation_counts_stay_distinct[None]` |
| 3b | Source evidence discarded | 8 | `test_evidence_is_returned_exactly_as_stored` |
| 4 | Original evidence overwritten on update | 4 | `test_updated_citation_count_keeps_the_original_evidence` |
| 5 | DOI index made unique | 10 | `test_two_work_ids_with_one_doi_are_stored_separately_and_flagged` |
| 6 | Shared-DOI conflicts not flagged | 7 | same |
| 7 | `count` ignores its filters | 14 | `test_filters_and_counts_agree` |

Notes:

- Defect 1 did not create silent duplicates: MongoDB's unique `_id` rejected
  the second insert with a duplicate-key error. The database constraint is
  the last line of defence when application code is wrong.
- Defect 2 was first caught by a single test. Two more were added (three
  institutions alternating updates; a later ingestion after the partner
  institution's), and it now fails three.

## 12. Docker verification

| Check | Result |
|---|---|
| `docker compose config` | valid; the default services are still only `mongodb` and `backend` |
| `docker compose up -d --build` | image built, backend started |
| `/health` | 200 `{"status":"healthy",…}` |
| `/ready` | 200 `{"status":"ready",…}` |
| Indexes created at startup by the restricted account | yes, all listed in section 5 |
| MongoDB stopped | `/ready` 503 in 3.0 s, `/health` 200 |
| MongoDB started again | `/ready` 200, same backend process |
| Containers recreated, volume kept | database state identical |
| Password / API key in backend logs | 0 occurrences |

## 13. Known limitations and unresolved risks

- **No ingestion job yet.** `store_batch` receives prepared records. Nothing
  fetches them from the APIs and stores them in one flow; that is the next
  milestone.
- **Intermediate payloads are not kept.** The first payloads and the latest
  ones are stored; versions in between survive only as history entries
  (hash, DOI, citation count, status).
- **History is capped at 50 changes** per publication.
- **16 MB document limit.** Fine for the records seen (largest about 73 KB)
  but a publication with thousands of authors plus evidence could approach
  it. The remedy is a separate evidence collection.
- **Offset pagination** becomes slow for very deep pages; keyset pagination
  would fix it when needed.
- **Sorting is by OpenAlex ID only.** Other sort orders (newest, most cited)
  will need their own indexes.
- **Conflict flags are never cleared automatically.** If OpenAlex later
  merges two works, the old flags stay as evidence until someone reviews
  them.
- **A crashed process leaves its run in `running`.** There is no reaper for
  stale runs yet. Stored publications are unaffected and a rerun is safe.
- **Removed publications are not detected.** If OpenAlex stops listing a
  work for an institution, the association stays.
- **Batch-dependent quality issues.** `duplicate_openalex_id` and
  `duplicate_doi` describe the batch a record arrived in, so the same
  publication can count as "updated" when the composition of a batch changes.
- **A readiness probe takes up to 3 s** when the database is down.
- **Standalone MongoDB**: no replica set, so no multi-document transactions
  and no automatic failover. The design does not need transactions.
- **The test server has no authentication**, so tests do not exercise the
  restricted account. That was verified separately in Docker (section 12).

## 14. What I Need to Understand for My Interview

**The one-sentence version.** Every publication has exactly one home in the
database, addressed by its OpenAlex ID; storing it again either changes
nothing or updates that one home, and what we originally received is never
thrown away.

**A picture to keep in mind.** Think of a library card catalogue. Each book
has one card, filed under its catalogue number (the OpenAlex ID). If a second
branch library (Heidelberg) also owns the book, we do not write a second
card; we add "also at Heidelberg" to the existing one. If a new edition
changes the page count (citation count), we update the card but staple the
original delivery note to it. And if two cards turn up claiming the same ISBN
(DOI), we do not glue them together; we put a red sticker on both and ask a
librarian.

### 1. Why did we choose MongoDB?

Our data is documents. A publication from OpenAlex is a nested structure with
a variable number of authors, affiliations and topics, and we want to keep it
together with its evidence and reconciliation result. In MongoDB that is one
document, read and written in one atomic operation. A relational design
would spread it over about ten tables and need transactions for every save.
The fields also change as the source APIs evolve, and a flexible schema
absorbs that, while Pydantic still validates everything on the way in and
out. Honest trade-off: MongoDB is weaker for joins and multi-document
transactions, and analytics across collections takes more care.

### 2. What is the difference between insertion and upsert?

An insert says "create this"; if it already exists you get an error or a
duplicate. An upsert says "make it so": update the document if it exists,
create it if it does not, as one atomic operation in the database. Example:
the first time we store W4417078037 it is created; the second time the same
call updates it. With "look first, then insert", two processes can both look,
both see nothing, and both insert. The upsert has no gap between looking and
writing.

### 3. How do we prevent duplicate publications?

Three layers. (1) The OpenAlex work ID is the document's `_id`, which MongoDB
keeps unique, so a second document for the same work cannot exist. (2) We
only write through atomic upserts on that ID. (3) DOIs are normalised before
storage, so the same DOI written three ways is one value. When we injected a
bug that inserted unconditionally, the database rejected the second insert
and 20 tests failed.

### 4. What is idempotency, and why is it important?

An operation is idempotent if doing it twice has the same effect as doing it
once. Ingestion gets repeated all the time: a nightly job, a retry after a
network failure, someone running it again to be sure. Measured: 20 records
stored gives 20; the same 20 again gives 20 with 20 "unchanged"; again with
7 changed citation counts gives 20 with 7 "updated" and 13 "unchanged".
Without idempotency every retry would inflate the publication counts the
analytics are built on.

### 5. What happens when two institutions share a publication?

It stays one publication. Its `institution_ids` set gains a second entry.
When Saarland and a partner institute both ingested the same three papers,
the collection still held 20 publications, three of them listing both
institutions, and filtering by either institution finds them. The set is
changed only with `$addToSet`, so a later update through one institution
cannot remove the other.

### 6. Why do we need database indexes?

Without an index MongoDB reads every document to answer a query; with one it
jumps to the matching entries, like a book's index. We index what we query:
DOI, institution with year, year, reconciliation status. Unique indexes also
enforce rules; ours is the `_id`. Indexes cost memory and slow down writes,
so there are only the ones a query uses. We verify use: a test reads the
query plan. That test caught a DOI index that existed but was never used.

### 7. How do we verify that database operations are correct?

By running them against a real MongoDB and checking the result independently.
106 tests use a throwaway server, each in its own database. They check
round-trips (what comes back equals what went in), the raw stored document
where it matters (unknown citations are `null`, not `0`), concurrent writers,
and failures. A 20-record golden dataset is compared with hand-written
expectations. And eight deliberate bugs were injected to prove the tests
notice.

### 8. Why are mocked tests insufficient for database constraints?

A mock returns what the test told it to return. It has no unique index, so
it cannot reject a duplicate; it has no query planner, so it cannot ignore an
index; it does not execute `$addToSet`. The rules we most need to rely on
are enforced inside MongoDB. Two real defects in this milestone were visible
only on a real server: the unused DOI index, and a readiness check that took
ten seconds because of how the driver combines two timeouts. Mocks are still
useful for simulating failures that are hard to cause, such as losing an
insert race.

### 9. How do we preserve provenance after updating records?

Three mechanisms in the one document. `original_sources` is written with
`$setOnInsert`, so it is set when the publication is first stored and never
again. `sources` holds the latest payloads, each with its retrieval time and
SHA-256. `history` gets an entry on every change: when, which run, DOI,
citation count, reconciliation status. So after the count went from 164 to
167 we can show the current value, the payload that first said 164, and the
run that brought each.

### 10. What happens if the database becomes unavailable during ingestion?

Each publication is stored by its own atomic operation, so there are no
half-written publications. The batch stops at the first database error. The
run is marked `partially_completed` (or `failed` if nothing was stored) with
its counters and the error type. Records stored before the failure stay.
Because storing is idempotent, the fix is to run the same batch again: in the
test, 2 of 5 were stored before the failure, and the rerun reported 3
inserted and 2 unchanged. Meanwhile `/ready` returns 503 so no traffic is
sent to an instance without a database, and the client reconnects by itself
when MongoDB returns.

## 15. Recommended next milestone

**Ingestion orchestration**: one service that, for an institution and a year,
pages through OpenAlex, looks up Crossref (and PubMed when a result needs
review), reconciles, and calls `store_batch`, recording source failures in
the run. Then read-only API endpoints over the repositories (publications
with filters and pagination, evidence for one publication, run history,
conflicts needing review), which the frontend and analytics can build on.
