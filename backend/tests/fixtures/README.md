# Test fixtures

Two kinds of fixture live here and must not be confused.

## `real/` — reference records from live APIs

Original records retrieved on 2026-12-20 for the four discrepancies found by
`scripts/compare_sources.py` (Saarland University, 2025), plus one record whose
title contains a non-ASCII character.

| File | Content |
| --- | --- |
| `crossref_<doi>.json` | Crossref `message` object for the DOI |
| `openalex_<doi>.json` | OpenAlex work for the DOI |
| `pubmed_evidence.json` | PubMed summaries: independent evidence on titles and dates |
| `expected_outcomes.json` | **Hand-curated** expected normalized values and the cause of each discrepancy |
| `expected_reconciliation.json` | **Hand-curated** expected reconciliation classifications, without and with PubMed evidence |

Each API file is `{"provenance": {...}, "record": {...}}`. `provenance` records
the source, DOI, request URL, UTC retrieval timestamp and any omitted fields;
`record` is the response exactly as returned. `/` in a DOI is written `_` in
file names.

To refresh them (this overwrites the files, so re-check
`expected_outcomes.json` against the new records afterwards):

    uv run --env-file ../.env python scripts/capture_reference_fixtures.py

### How the expected outcomes were established

`expected_outcomes.json` and `expected_reconciliation.json` were written by
hand from the raw records, the PubMed evidence and the documented
classification rules. Neither was produced by running the code under test, so
the tests compare the implementation against an independent reading of the
data rather than against itself.

### Known limitations

- Records are snapshots. Citation counts, topics and even dates change
  upstream; a refreshed fixture may legitimately disagree with the curated
  expectations.
- The Crossref `reference` list is removed to keep files small. Nothing in
  ResearchLens reads it. All other fields are untouched.
- OpenAlex records contain only the fields selected by
  `OpenAlexClient.get_works`, which is what the application receives.
- Publisher pages (ScienceDirect, JACC) answered HTTP 403 to automated
  requests, so publisher publication histories were **not** verified. PubMed
  is the only external evidence, and it does not index the Physics Reports
  article.
- No credentials are stored. The OpenAlex API key and Crossref contact email
  are sent with the request but never written to a fixture. Records do contain
  public author metadata as published by the sources, including affiliation
  strings.

## `synthetic/` — invented records

Hand-written records with made-up identifiers (DOI prefix `10.5555`, OpenAlex
IDs such as `W1000000001`). They describe no real publication and exist to
exercise every field at once. Edge cases (missing, null and malformed values)
are built inline in the tests by modifying copies of these records.

Reconciliation edge cases use the `make_publication` and `make_crossref`
factories in `tests/conftest.py`, which build small synthetic models that
agree with each other; each test overrides only the values it is about.

## Golden persistence dataset

`golden_persistence_expected.json` holds hand-written expectations for storing
a 20-record dataset in MongoDB. The dataset itself is not a file: it is built
by `scripts/persist_golden_dataset.py` from the fixtures above, namely the
five real records in `real/` and fifteen variations of the synthetic pair in
`synthetic/` (the variations are listed in the script). The synthetic records
are invented and say nothing about real publications.
