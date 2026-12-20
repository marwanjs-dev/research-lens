# Milestone: research and data quality analytics

Status: implemented and verified on 2026-12-20. Every number below was produced by
running the code; nothing is estimated.

## What it does

`backend/src/researchlens_backend/services/analytics.py` holds one class,
`AnalyticsService(database)`, with five read-only methods. It never writes.

| Method | Answers |
|---|---|
| `overview(filters)` | How many work records, with/without DOI, citation statistics, publication years covered |
| `trends(filters)` | Work records and citation statistics per publication year |
| `topics(filters, limit)` | Most frequent research topics |
| `collaboration(filters, limit)` | Institutions that most often share a work record with the selected one |
| `quality(filters)` | Reconciliation statuses, field agreement, missing metadata, Crossref outcomes, identity conflicts, issues |

`AnalyticsFilter`: `institution_id`, `from_year`, `to_year`, `status`
(reconciliation status) and `exclude_identity_conflicts` (default `false`).
All five methods build their MongoDB `$match` from the same function,
`selection(filters)`, which reuses the publication repository's `build_query`.
A filter therefore cannot apply to one statistic and not another, and the
analytics always select the same records as the publication list.

## Definitions (these are what the numbers mean)

- **Work record** – one stored OpenAlex work. It is *not* a confirmed unique
  publication: two records may describe the same paper. Records are never
  merged by DOI. `records_with_identity_conflicts` says how many records in
  the selection are flagged; `exclude_identity_conflicts=true` leaves them out.
- **Citation statistics** – `known` records have a citation count (0 is a
  known value), `unknown` have none. `total`, `mean` and `median` use known
  counts only; the mean divides by `known`. With no known count all three are
  `null`, never 0.
- **Trends** – grouped by *publication year*. `citations.total` for 2025 is
  the citations that works published in 2025 have collected so far, **not**
  citations received during 2025. Records without a year are reported as
  `year_unknown` and belong to no year row.
- **Topics** – a record counts once for each of its topics, so topic counts
  add up to more than the number of records. `share` = records with the
  topic / records in the selection.
- **Collaboration** – needs an institution. A collaborator is any other
  institution among the authors' affiliations of a work record of the selected
  institution. Counted once per record, however many of its authors are there;
  the institution itself is never listed.
- **Institution filter** – a record ingested for two institutions counts for
  each. Institutional totals must not be added up: the unfiltered total counts
  the record once.
- **Agreement rate** – `(match + equivalent) / compared`, where `compared`
  = match + equivalent + explained_difference + conflict. It measures whether
  OpenAlex and Crossref say the same thing, **not** whether they are right:
  both can agree on a wrong value.
- **Unresolved rate** – `conflict / compared`. An explained difference (for
  example online year vs print year, backed by evidence) is neither agreement
  nor conflict.
- **Missing / retrieval_error / invalid** – nothing to compare. They are in
  the counts but in no rate's denominator.
- **Missing metadata rate** – records where OpenAlex has no value for the
  field / records in the selection.
- **Identity conflicts** – `records_flagged`: records carrying a `shared_doi`
  or `doi_changed` flag. Flags are historical: they are set when the conflict
  is seen and never removed. `records_sharing_doi_now`: records in the
  selection whose DOI is currently also held by another stored record
  (anywhere in the database, not only in the selection).
- **Current state, not run statistics** – analytics describe what is stored
  now. An ingestion run's counters (`GET /ingestions/{id}`) describe what
  that run did. A record ingested twice is one record here and two "processed"
  across the runs.
- **Provenance** – at most the 50 newest evidence snapshots are kept per
  record; analytics use the latest reconciliation only.

## Golden analytics

Expected values: `backend/tests/fixtures/golden_analytics_expected.json`,
written by hand from the design of the 20-record golden dataset (the file
shows the arithmetic). The collaboration ranking is additionally checked
against a count made in plain Python over the raw saved API payloads, which
shares no code with normalisation, storage or the aggregation pipeline.

| Statistic (golden dataset) | Expected = actual |
|---|---|
| Work records, all / Saarland / partner | 20 / 20 / 3 (global total is 20, not 23) |
| With / without DOI | 18 / 2 |
| Citations known / unknown | 19 / 1 |
| Total / mean / median | 698 / 36.74 / 10 |
| Partner (three known zeros) | total 0, mean 0.0 |
| Without identity conflicts | 18 records, total 669, mean 39.35, median 9 |
| 2024 | 4 records, total 0 |
| 2025 | 16 records, 15 known, total 698, mean 46.53, median 13 |
| Topics | 17 distinct; two synthetic topics on 15 records each; counts add up to 45 |
| Top collaborator of Saarland | Institut für Beispiele, 15 shared records |
| Statuses | match 9, equivalent 1, explained 6, conflict 1, missing 3 |
| Title agreement | 16 / 17 |
| Year agreement / unresolved | 11 / 17 and 1 / 17 (5 explained) |
| Identity conflicts | 2 flagged, 2 sharing a DOI now |

Edge cases with their own tests: the same citation count twice, a known zero,
unknown counts, only unknown counts (null), an even number of counts (midpoint
median), no publications, records without a year, a topic listed twice on one
record, several authors from one collaborating institution, a record that was
never reconciled, a DOI changed in the past versus a DOI shared now.

## Injected defects

Each was applied alone, the analytics tests were run, and the file was
restored (SHA-256 checked).

| Defect | Failing tests |
|---|---|
| Unknown citation counts included in the mean's denominator | 3 |
| Shared publications counted once per institution in the global overview | 9 |
| Institution filter ignored in the trends calculation | 4 |
| Explained differences counted as unresolved conflicts | 1 |

## Live data (application database, 2026-12-20)

120 work records from the Milestone A demonstration runs. These are the first
records OpenAlex returned, not a random sample, so they do not describe the
institutions as a whole.

| | All | Saarland (I91712215) | Heidelberg (I223822909) |
|---|---|---|---|
| Work records | 120 | 100 | 20 |
| Known / unknown citations | 120 / 0 | 100 / 0 | 20 / 0 |
| Total citations | 21,124 | 8,028 | 13,096 |
| Mean / median | 176.03 / 57 | 80.28 / 51.5 | 654.8 / 546 |
| Distinct topics | 246 | 203 | 50 |
| match / equivalent / conflict / missing | 102 / 3 / 10 / 5 | 84 / 3 / 8 / 5 | 18 / 0 / 2 / 0 |
| Title agreement | 111 / 115 | 93 / 95 | 18 / 20 |
| Year agreement | 109 / 115 | 89 / 95 | 20 / 20 |
| Crossref retrieved / not found | 115 / 5 | 95 / 5 | 20 / 0 |
| Identity conflicts | 0 | 0 | 0 |

Top collaborators of Saarland: LMU München 15, Harvard University 14, Charité
Berlin 14, Inserm 11, CIBERCV 11 (916 distinct). Of Heidelberg: TU Munich 11,
University of Washington 9 (723 distinct). Most frequent Saarland topics:
Topic Modeling 11, Natural Language Processing Techniques 9, Heart Failure
Treatment and Management 8.

These figures match the ingestion run reports (84 + 18 = 102 matches,
8 + 2 = 10 conflicts, 5 DOIs not found in Crossref).

## Limitations

- Statistics are computed on request; nothing is cached. Citation lists are
  read into the backend to compute the median, fine for thousands of records,
  not for millions.
- Topic and collaborator names are those on the first matching record.
- Only the three compared fields (DOI, title, publication year) have agreement
  rates; nothing else is compared with Crossref.
- No test covers concurrent ingestion while analytics run.
