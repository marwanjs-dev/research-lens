# Milestone: evidence-aware reconciliation and quality reporting

Date: 2026-12-20

## Summary

ResearchLens now compares OpenAlex with Crossref field by field, says *why*
two values differ when evidence shows why, and flags the rest for a person.
It also checks each record for data quality problems and aggregates everything
into a report with documented denominators.

On the same 20 Saarland University publications as before, the engine reports
16 matches, 1 equivalent, 2 explained differences and 1 unresolved conflict.

The previous milestone was re-checked first: the tree was clean, its quality
gate still passed and its fixtures were intact. `CrossrefMetadata` gained two
fields that reconciliation needs: `raw_doi` (the DOI as Crossref wrote it) and
`created` (when Crossref registered the DOI).

## Architecture

    acquisition      OpenAlexClient, CrossrefClient, PubMedClient   (network)
         │
    normalization    normalize_openalex / _crossref / _pubmed        (pure)
         │           → Publication, CrossrefMetadata, ExternalEvidence
         │
    reconciliation   compare_doi / compare_title / compare_year      (pure)
         │           reconcile_publication, flag_duplicates
         │           → ReconciliationResult
         │
    aggregation      build_quality_report                            (pure)
                     → QualityReport

Only the top layer touches the network. `scripts/compare_sources.py` wires the
layers together and prints; it contains no comparison rules.

| Module | Role |
| --- | --- |
| `reconciliation/models.py` | `FieldComparison`, `Evidence`, `QualityIssue`, `ReconciliationResult`, `QualityReport` |
| `reconciliation/fields.py` | The three field rules |
| `reconciliation/engine.py` | Publication-level result, overall status, duplicates |
| `reconciliation/checks.py` | Single-record data quality checks, `IngestionScope` |
| `reconciliation/report.py` | Aggregation |
| `models/sources.py` | `SourceRetrieval`, `ExternalEvidence` |
| `ingestions/pubmed.py`, `normalization/pubmed.py` | Third-source evidence |

Every result model is immutable, strictly typed and round-trips through JSON,
so it can be stored or sent to a frontend unchanged.

## Classifications

| Classification | Meaning | Manual review |
| --- | --- | --- |
| `match` | Identical values | No |
| `equivalent` | Same content, different representation | No |
| `explained_difference` | Values differ and evidence shows why | No |
| `conflict` | Values differ and nothing explains it | Yes |
| `missing` | A value, or the whole Crossref record, is absent | No |
| `invalid` | A value was present but unusable | Yes |
| `retrieval_error` | Crossref could not be reached | No (retry) |

Retrieval is recorded separately in `ReconciliationResult.crossref`
(`retrieved`, `not_found`, `error`, `not_attempted`), so "Crossref has no such
record" is never confused with "the request failed".

### DOI (`compare_doi`)

| Condition | Result |
| --- | --- |
| OpenAlex DOI malformed | `invalid` |
| OpenAlex has no DOI | `missing` |
| Normalized DOIs differ | `conflict` |
| Same normalized DOI, identical strings | `match` |
| Same normalized DOI, different strings | `equivalent` |

A DOI conflict means the two records describe different publications. Their
titles and years are then **not compared**, even if they look alike.

### Title (`compare_title`)

Titles are compared through `title_key`: Unicode NFKC, case-folded,
whitespace-collapsed, with typographic quotes and dashes folded to ASCII.
Words are never changed. Rules are tried in this order:

| # | Condition | Result |
| --- | --- | --- |
| 1 | A title is absent | `missing`, or `invalid` if the source value was unusable |
| 2 | No Crossref subtitle; strings identical | `match` |
| 3 | No Crossref subtitle; keys equal | `equivalent` |
| 4 | OpenAlex = Crossref title + separator + Crossref subtitle | `equivalent`, citing the subtitle |
| 5 | OpenAlex = Crossref title; Crossref also has a subtitle | `explained_difference` |
| 6 | One title continues the other after subtitle punctuation, **and** an external source has exactly the longer title | `explained_difference`, citing that source |
| 7 | Same as 6 but without confirmation | `conflict` ("suspected subtitle") |
| 8 | Anything else | `conflict` |

A shared prefix is never enough. "Deep learning" and "Deep learning for
vision" are a conflict, even if a third source agrees with one of them.
A character-similarity score is attached to every conflict as supplementary
evidence and never affects the classification.

### Publication year (`compare_year`)

The OpenAlex `publication_year` is compared with the year of Crossref's
`published` date.

| # | Condition | Result |
| --- | --- | --- |
| 1 | A year is absent | `missing` or `invalid` |
| 2 | Years equal | `match` |
| 3 | OpenAlex year equals the year of Crossref's online, print or issued date | `explained_difference` |
| 4 | An external source records an electronic date and an issue date whose years are exactly the two years in question | `explained_difference` |
| 5 | Anything else | `conflict` |

A one-year gap alone explains nothing. The Crossref DOI registration date is
attached as context when it falls in the OpenAlex year, labelled as not being
a publication date, and does not change the result.

Citation counts, authors, affiliations and topics are carried in
`ReconciliationResult.publication` for analytics and are not compared.
Citation counts differ between databases by design.

### Overall publication status (`overall_status`)

The first matching rule wins:

1. Crossref lookup failed → `retrieval_error`
2. No lookup possible → `invalid` if the DOI is malformed, otherwise `missing`
3. Crossref has no record → `missing`
4. DOI comparison is `conflict`, `invalid` or `missing` → that classification
5. Otherwise the most severe of the title and year classifications, in the
   order `conflict` > `invalid` > `missing` > `explained_difference` >
   `equivalent` > `match`

DOI notation never lowers the status: OpenAlex writes DOIs as URLs and
Crossref writes them bare, so otherwise no real record could ever be `match`.
`needs_review` is true when any field needs review. The status is a summary
only; every field result and every issue stays on the result.

## Evidence requirements

| Claim | Accepted evidence | Not accepted |
| --- | --- | --- |
| Same title, split differently | The Crossref `subtitle` field | Shared prefix, similarity score |
| A source omits a subtitle | A third source with exactly the longer title | Punctuation after the shared part |
| Online-first vs. issue date | Crossref online/print dates, or a third source with both dates | A one-year gap; the DOI registration date |

External evidence is requested only for publications whose first comparison
needs review, so it can explain a difference but cannot disturb an agreement.

## Data quality checks

Errors are values that failed validation. Warnings are absent or suspicious
metadata. Neither removes a record.

| Code | Severity | Meaning |
| --- | --- | --- |
| `invalid_doi` | error | Malformed DOI |
| `invalid_value` | error | Any other unusable source value (OpenAlex or Crossref) |
| `doi_identity_conflict` | error | Crossref record carries another DOI |
| `duplicate_openalex_id` | error | Same work more than once |
| `conflicting_identifiers` | error | One OpenAlex ID seen with different DOIs |
| `duplicate_doi` | warning | DOI shared by several records |
| `missing_doi`, `missing_title`, `missing_publication_year`, `missing_source`, `missing_authors`, `missing_affiliations`, `missing_topics` | warning | Analytically important metadata absent |
| `inconsistent_publication_year` | warning | OpenAlex year disagrees with its own date |
| `suspicious_doi` | warning | DOI had to be extracted from surrounding text |
| `publication_year_out_of_scope` | warning | OpenAlex year differs from the requested year |
| `no_institution_association` | warning | No author affiliated with the requested institution |
| `unresolved_conflict` | warning | One per conflicting field |

Scope uses OpenAlex's `publication_year` because that is what the OpenAlex
filter selects on. A different Crossref year is a comparison result, not a
scope violation. Citation counts are never flagged, however large.

## Aggregation formulas

Let *R* = records reconciled (each has a `ReconciliationResult`).

| Metric | Formula | Denominator |
| --- | --- | --- |
| `records_processed` | *R* + `records_rejected` | — |
| `records_rejected` | Raw records with no usable OpenAlex ID | — |
| `doi_valid` + `doi_missing` + `doi_invalid` | = *R* | *R* |
| `crossref_retrieved` + `_not_found` + `_errors` + `_not_attempted` | = *R* | *R* |
| `status_counts` (seven values) | sum = *R* | *R* |
| `needs_review` | Records with any field needing review | *R* |
| `duplicate_openalex_id_records` | *R* − unique OpenAlex IDs | — |
| `duplicate_doi_records` | `doi_valid` − unique DOIs | — |
| Field `counts` | One classification per record, sum = *R* | *R* |
| Field `compared` | match + equivalent + explained_difference + conflict | — |
| Field `agreement_rate` | (match + equivalent) / `compared` | `compared` |
| Field `unresolved_rate` | conflict / `compared` | `compared` |
| Issue `records` / `occurrences` | Records having the code / total findings | not exclusive |

Record-level groups each count a record exactly once. Issue counts do not: a
record with three problems appears under three codes. Rates are `None` when
nothing was compared. "Agreement" means the two databases agree, not that the
value is correct.

## Real-world experiment

Same 20 DOIs as the earlier experiments, retrieved live on 2026-12-20. All 20
Crossref lookups succeeded; no missing or invalid DOIs, no duplicates.

| | Original script | After subtitle fix | Reconciliation engine |
| --- | --- | --- | --- |
| Agree | 16 "Match" | 17 "Match" | 16 `match` + 1 `equivalent` |
| Explained | — | — | 2 `explained_difference` |
| Unresolved | 4 "Conflict" | 3 "Conflict" | 1 `conflict` |
| Manual review | not tracked | not tracked | 1 |

| DOI | Before | Now | Why |
| --- | --- | --- | --- |
| `10.1001/jama.2025.3833` | Match | `equivalent` | Same title, but Crossref splits it into title and subtitle. More precise, not a change of verdict. |
| `10.1056/nejmoa2515458` | Conflict | `explained_difference` | PubMed: electronic 2025-12-06, issue 2026-03-12. |
| `10.1016/j.jacc.2025.07.049` | Conflict | `explained_difference` | PubMed's title is exactly the OpenAlex title; Crossref lacks the subtitle. |
| `10.1016/j.physrep.2025.11.001` | Conflict | `conflict` | No evidence. PubMed does not index it; the Crossref registration date matches OpenAlex but is not a publication date. |

Field level: title agreement 19/20 (95%), year agreement 18/20 (90%), one
unresolved year (5%). DOI: 20/20 equivalent, none identical strings.

The rules were written and their expected outcomes curated before this run,
and were not adjusted afterwards.

### What is a genuine error?

- **Not an error:** `equivalent` and `explained_difference`. The sources
  describe the same fact differently, or describe different facts (online vs.
  print) correctly.
- **A defect in one record:** the JACC subtitle missing from Crossref. It is
  explained, and it is still true that the Crossref record is incomplete.
- **Unknown:** the Physics Reports year. Either source may be "right"; they
  probably report different events, but nothing here proves it.
- **Our own errors** are a separate category: the earlier JAMA "conflict" was
  a bug in the script, not in the data.

## Limitations

- **Shared upstream.** OpenAlex ingests Crossref, and Crossref and PubMed are
  both fed by the publisher. Agreement between them often means "the same
  deposit was copied", not independent confirmation. PubMed is a second
  channel from the publisher, not an independent observer. Only the
  publisher's own page is primary evidence, and it could not be fetched
  (HTTP 403).
- PubMed covers biomedicine only. Evidence is unavailable for other fields, so
  their differences stay unresolved more often. This is a coverage bias, not a
  quality signal.
- Only DOI, title and year are compared.
- OpenAlex is reconciled only against Crossref records found by DOI. Works
  without a DOI cannot be reconciled.
- The institution check uses direct affiliations; it does not follow
  parent-child institution lineage.
- PubMed dates such as "2025 Jan-Feb" are flagged as unrecognised, not parsed.
- Title markup (`<i>`, MathML) is not stripped and can cause conflicts.
- 20 records are a demonstration, not a statistical sample.

## Golden dataset methodology

- Real records: `tests/fixtures/real/` (raw API responses with provenance).
- Expected normalization: `expected_outcomes.json` (previous milestone).
- Expected reconciliation: `expected_reconciliation.json`, written by hand
  from the rules above and the evidence, for two scenarios per record: without
  and with PubMed evidence.
- Synthetic cases: built in the tests from two small factory fixtures, each
  with a hand-written expected classification. The aggregated report test
  uses a ten-record dataset whose every expected number was worked out on
  paper and is written out in full in the test.

No expected value was produced by running the code under test.

## Tests and quality gate

Run from `backend/` on 2026-12-20:

| Check | Result |
| --- | --- |
| `uv sync --locked` | Passed |
| `uv run ruff check .` | Passed |
| `uv run ruff format --check .` | Passed (55 files) |
| `uv run mypy` | Passed (50 files, strict) |
| Offline pytest | 441 passed |
| Live pytest | 3 passed |
| Coverage | 96% overall; 100% line and branch on `reconciliation`, `normalization`, `models`, `validation` and `ingestions/pubmed.py` |

### Deliberate defect experiments

Each defect was introduced alone, the offline suite run, and the source
restored (verified by hash).

| # | Defect | Tests failed |
| --- | --- | --- |
| 1 | DOI compared without normalization | 25 |
| 2 | Every one-year difference classified as explained | 15 |
| 3 | Titles sharing a prefix classified as equivalent | 17 |
| 4a | Agreement rate divided by all records | 2 |
| 4b | Review count counts fields, not records | 1, then 2 |
| 4c | Error count counts issues, not records | 1, then 2 |
| 5 | Similarity above 0.9 decides equivalence | 3 |
| 6 | Metadata compared despite different DOIs | 2 |
| 7 | Overall status ignores the year | 12 |
| 8 | DOI registration date accepted as explanation | 8 |

No defect survived. Defects 4b and 4c were each caught by a single test (the
full-report equality), which is thin, so a second targeted test was added;
both now fail two tests.

## What I Need to Understand for My Interview

**The core idea.** Two databases disagreeing is a question, not an answer.
The engine sorts each difference into "same thing written differently",
"different things, and here is the proof", or "unknown, ask a human".

**Three representative examples.**

- *JAMA.* OpenAlex: "Intravenous Ferric… Deficiency: The FAIR-HF2… Trial".
  Crossref title: "Intravenous Ferric… Deficiency", subtitle: "The FAIR-HF2…
  Trial". Rule 4 in `compare_title`
  ([fields.py:83](../backend/src/researchlens_backend/reconciliation/fields.py))
  rebuilds the title from Crossref's own two fields → `equivalent`.
- *NEJM.* OpenAlex 2025, Crossref 2026. Crossref has only a print date, so
  nothing in the two records explains it. PubMed has both dates, one per
  year → rule 4 in `compare_year` → `explained_difference`.
- *Physics Reports.* Same shape as NEJM, but PubMed has no record. The engine
  refuses to guess → `conflict`, manual review. This is the case that proves
  the engine is not just pattern-matching "one year apart".

**Why evidence instead of heuristics?** A heuristic ("one year apart is
probably online-first") is right often and wrong silently. With evidence
attached, each classification can be audited by a person.

**Why is fuzzy similarity only supplementary?** "A study of things" and "A
study of thinks" are 94% similar and different. Similarity measures spelling,
not identity, so it is shown to the reviewer and never decides.

**Why gate on DOI first?** If the DOIs differ, the records are about different
papers. Reporting "titles match" would be a false statement. See
`reconcile_publication`
([engine.py:43](../backend/src/researchlens_backend/reconciliation/engine.py)).

**Why separate retrieval from comparison?** "Crossref was down" and "Crossref
has no title" need different responses: retry versus investigate.

**Why one status but many findings?** A dashboard needs one bucket per record
so percentages add up to 100%. A reviewer needs every problem. `status` gives
the first; `fields` and `issues` keep the second.

**Why do denominators matter?** "95% title agreement" out of what? Dividing by
all records would count unreachable records as disagreements. Rates therefore
use `compared`, defined in `_field_summary`
([report.py:70](../backend/src/researchlens_backend/reconciliation/report.py)).

**Why is agreement not accuracy?** OpenAlex gets much of its data from
Crossref. Two copies of one deposit agreeing proves the copy worked.

### Five likely interview questions

1. **How do you decide two titles are the same?**
   Normalize both to a comparison key (Unicode form, case, whitespace,
   typographic punctuation) and require equality. Subtitles are joined only
   from the source's own subtitle field. I never use a similarity threshold,
   because near-identical strings can be different titles.

2. **A paper shows 2025 in one source and 2026 in another. Which is right?**
   Possibly both: online in 2025, in an issue in 2026. I classify it as
   explained only if dated evidence shows both events, from Crossref's own
   online/print dates or a third source. Otherwise it stays an unresolved
   conflict. A one-year gap by itself is not evidence.

3. **How do you avoid double-counting in the report?**
   Each record gets exactly one overall status, so the status counts sum to
   the number of records, and tests assert that. Issues are deliberately
   non-exclusive and are reported with both "records affected" and
   "occurrences". Rates use an explicit `compared` denominator.

4. **How do you know your tests would catch a wrong rule?**
   Expected outcomes are curated by hand from raw records, not generated by
   the code. I then broke the code ten ways on purpose, including the three
   tempting shortcuts (skip DOI normalization, explain every one-year gap,
   accept shared prefixes), and confirmed each made tests fail.

5. **What are the limits of this approach?**
   The sources are not independent: all are fed by publishers, and OpenAlex
   ingests Crossref. External evidence exists mainly for biomedicine, so other
   fields stay unresolved more often. Only three fields are compared, and
   publisher pages, the primary source, could not be fetched automatically.

## Recommended next milestone

MongoDB persistence: repositories for `Publication`, `ReconciliationResult`
and `QualityReport` with unique indexes on OpenAlex ID, idempotent upserts,
and an ingestion run record (scope, timestamps, report) so that results from
different runs can be compared over time.
