# Milestone: canonical scholarly data models and normalization

Date: 2026-12-20

## Summary

OpenAlex and Crossref records are now converted into one set of strictly typed
models by two pure functions. The four disagreements found by
`scripts/compare_sources.py` were traced to their causes: two are differences
in what "publication date" means, one was a defect in our own extraction, and
one is a gap in the Crossref record. The `�` in the script output was an
output-encoding defect in the script, not corrupt data.

## Data flow

    OpenAlexClient / CrossrefClient      (network; returns raw dicts)
              │
              ▼
    normalize_openalex / normalize_crossref   (pure; no I/O)
              │
              ▼
    Publication / CrossrefMetadata        (immutable, validated)
              │
              ▼
    reconciliation, MongoDB, analytics    (future milestones)

## Canonical models (`researchlens_backend.models`)

| Model | Fields |
| --- | --- |
| `Institution` | `openalex_id`, `name`, `ror`, `country_code` |
| `Author` | `openalex_id`, `name`, `orcid`, `institutions` |
| `Topic` | `openalex_id`, `name`, `score`, `subfield`, `field`, `domain` |
| `Source` | `openalex_id`, `name`, `type`, `issn_l` |
| `Publication` | `openalex_id`, `doi`, `doi_status`, `raw_doi`, `title`, `publication_year`, `publication_date`, `citation_count`, `publication_type`, `source`, `authors`, `topics`, `issues` |
| `CrossrefMetadata` | `doi`, `raw_doi`, `title`, `subtitle`, `published`, `published_online`, `published_print`, `issued`, `created`, `issues`; derived `full_title` and `*_year` |
| `PartialDate` | `year`, `month`, `day`; derived `precision`, `to_date()` |
| `DataIssue` | `field`, `problem`, `raw_value` |

Rules shared by every model:

- **Strict and immutable.** No type coercion (`"12"` is not `12`), unknown
  fields are rejected, instances are frozen, collections are tuples.
- **`None` means unknown.** `citation_count=0` is a real zero;
  `citation_count=None` means the source did not say.
- **Invalid values cannot be constructed.** A negative citation count, month
  13 or 30 February raises `ValidationError`.
- **Dates keep their precision.** `PartialDate(2026, 2)` is "February 2026";
  it has no day and `to_date()` returns `None` rather than inventing one.
- **DOI state is explicit.** `doi_status` is `valid`, `missing` or `invalid`;
  `raw_doi` keeps the source string as evidence.
- **Identifiers are stored bare:** `W4408974044`, `0000-0002-3862-8333`,
  `043j0f473`, `10.1001/jama.2025.3833`.

## Normalization (`researchlens_backend.normalization`)

`normalize_openalex(raw) -> Publication` and
`normalize_crossref(raw) -> CrossrefMetadata` follow one rule for every field:

| Source value | Result |
| --- | --- |
| Absent, `null`, or empty | `None` (or an empty tuple). Not an error. |
| Present and usable | The cleaned value. |
| Present but unusable | `None`, plus a `DataIssue` recording the field, the problem and the raw value. |
| Record has no identity | `NormalizationError`. |

"No identity" means the input is not a JSON object, an OpenAlex work has no
valid work ID, or a Crossref record has no DOI ("has no DOI") or an unusable
one ("has an invalid DOI").

Text is whitespace-collapsed and Unicode NFC-normalized; no character is
replaced or removed. DOI handling reuses the existing `normalize_doi`.

## The four discrepancies

Evidence: the raw records in `backend/tests/fixtures/real/`, retrieved
2026-12-20, and PubMed summaries. Publisher pages (ScienceDirect, JACC)
returned HTTP 403 to automated requests and were **not** verified.

| DOI | Observation | Cause | Status |
| --- | --- | --- | --- |
| `10.1016/j.physrep.2025.11.001` | OpenAlex 2025, Crossref 2026 | Crossref holds only a print date, February 2026 (volume 1159), so `published` and `issued` are 2026. OpenAlex reports 2025-11-14, the day Crossref created the DOI record; the Crossref copyright line reads 2025. | Date-semantics difference. The publisher's online date is **unverified** (not in PubMed, publisher page blocked). |
| `10.1056/nejmoa2515458` | OpenAlex 2025, Crossref 2026 | PubMed: electronic publication 2025 Dec 6, print issue 2026 Mar 12. Crossref was given only the print date; OpenAlex reports the online date. | Date-semantics difference; online-first **confirmed** by PubMed. |
| `10.1001/jama.2025.3833` | Crossref title lacked the subtitle | Crossref stores "The FAIR-HF2 DZHK05 Randomized Clinical Trial" in its separate `subtitle` field. Our script read only `title`. | **Our extraction defect.** Fixed: title and subtitle are kept separately and joined for comparison. |
| `10.1016/j.jacc.2025.07.049` | Crossref title lacked the subtitle | The Crossref `subtitle` list is empty and the publisher's `articletitle` assertion omits it too. PubMed carries the full title, agreeing with OpenAlex. | **Upstream difference**: the Crossref record is less complete. Not a defect in our code; still reported as a conflict. |

Neither year conflict means a source is wrong. Both sources are internally
consistent; they answer different questions (first online vs. journal issue).

After the fix, the same 20 publications give 17 agreements and 3
disagreements (previously 16 and 4).

Two further observations from the same records:

- Crossref's `published` is derived, not deposited. For these records it
  equals the print date because no online date was deposited.
- OpenAlex always returns a full `YYYY-MM-DD` date. For the JACC article it
  returns 2025-10-01 while Crossref says October 2025 and PubMed says
  2025 Oct 14, so the day appears to be padded upstream. This cannot be
  detected from the OpenAlex record alone.

## Unicode investigation

Symptom: `Alzheimer�s disease` and `�` instead of `—` in
`reconciliation_results.txt`.

| Stage | Finding |
| --- | --- |
| API response | Correct. Both APIs return U+2019 (`’`). |
| Python processing | Correct. The string holds U+2019. |
| Writing output | **Defect.** When stdout is redirected to a file, Python on Windows encodes with the ANSI code page (cp1256 on the development machine). `’` was written as byte `0x92` and `—` as `0x97`. |
| Rendering | Those bytes are not valid UTF-8, so UTF-8 viewers show U+FFFD (`�`). |

The same defect also crashes the script outright for any character the code
page lacks; `Ö` raised `UnicodeEncodeError` during this investigation.

Resolution: the script now sets stdout to UTF-8 (`use_utf8_stdout`). The
results file was regenerated; it is valid UTF-8 and contains `’` as
`E2 80 99`. No characters are substituted anywhere.

## Data quality assumptions

- OpenAlex is the source of record identity (work ID), authors, affiliations
  and topics. Crossref contributes titles and dates for comparison.
- A record with unusable optional fields is still a valid publication.
- Only the first Crossref title and subtitle are used; extra entries are
  reported as an issue.
- An OpenAlex institution without an ID is skipped (and reported), because
  analytics group by institution ID.

## Limitations

- Identifier checks are syntactic. ORCID checksums are not verified and no
  identifier is checked for existence.
- `normalize_doi` (unchanged) finds a DOI anywhere inside a string and stops
  at whitespace, so `"see 10.1234/abc def"` yields `10.1234/abc`.
- Titles keep any markup the source embeds (for example `<i>` or MathML).
- `full_title` joins with `": "`, matching OpenAlex and PubMed for the records
  examined; other publishers may punctuate differently.
- Missing and empty author lists are both an empty tuple.
- Reference fixtures are snapshots; upstream values change over time.
- Publisher publication histories were not verified (HTTP 403).

## Tests and quality gate

Run from `backend/` on 2026-12-20:

| Check | Result |
| --- | --- |
| `uv sync --locked` | Passed |
| `uv run ruff check .` | Passed |
| `uv run ruff format --check .` | Passed (41 files) |
| `uv run mypy` | Passed (36 files, strict) |
| `uv run python -m pytest -m "not live" --cov` | 252 passed |
| `uv run --env-file ../.env python -m pytest -m live` | 3 passed |
| Coverage | 93% overall; 100% line and branch for `models`, `normalization` and `validation` |

Before this milestone the committed gate was failing: `test_identifiers.py`
imported a module that did not exist (collection error), with 9 Ruff errors,
5 unformatted files and 2 mypy errors.

Expected values in the tests are written by hand. For real records they live
in `backend/tests/fixtures/real/expected_outcomes.json`, curated from the raw
records and PubMed, not from the output of the functions under test.

### Deliberate defect experiments

Each defect was introduced alone, the offline suite was run, and the source
was restored (verified byte-for-byte by hash).

| Defect introduced | Tests failed |
| --- | --- |
| DOI no longer lower-cased | 28 |
| OpenAlex ID accepted for any entity type | 3 |
| Invalid DOI reported as missing | 4 |
| Crossref subtitle ignored | 16 |
| Partial Crossref dates padded to day 1 | 10 |
| Print date read from `published` | 21 |
| Unknown citation count turned into 0 | 7 |
| Negative integers accepted | 2 |

All eight were detected.

## Understanding the implementation

**Why two layers (models and normalizers)?** The models say what a valid
record *is*; the normalizers decide what to do with messy input. Keeping them
apart means anything holding a `Publication` can trust it, wherever it came
from, while the policy for bad input lives in one place.

**Why pure functions?** `normalize_openalex` takes a dict and returns a model.
It makes no requests and writes nothing, so it can be tested with a JSON file,
gives the same answer every time, and can be re-run over stored raw records
if the rules change.

**Why not raise on every bad value?** A paper with a malformed ORCID for one
of 50 authors is still a paper. Dropping it would bias the analytics toward
records with tidy metadata. So bad optional values become `None` and are
written to `issues`, which makes data quality measurable instead of hidden.

**Why not coerce instead?** Turning `"12"` into `12`, `-1` into `0` or
"2026" into "2026-01-01" produces values that look trustworthy and are not.
The JACC record shows the cost: a padded day is indistinguishable from a real
one once stored.

**Why `PartialDate` instead of `datetime.date`?** `date` cannot represent
"February 2026". A reconciliation engine needs to know that "2026-02" and
"2026-02-01" may be the same fact at different precision, not a conflict.

**Why keep four Crossref dates?** The year conflicts existed only because one
number was being compared with another that meant something else. With online
and print dates kept apart, reconciliation can compare like with like.

**Why `doi_status`?** `doi=None` alone cannot distinguish "the source has no
DOI" from "the source has a broken DOI". Those call for different actions.

**Why frozen models and tuples?** Immutable values cannot be changed by a
later pipeline step, are safe to share, are hashable, and rule out the
shared-mutable-default bug.

**How do we know the tests are meaningful?** Expected values are independent
of the code, and eight deliberately introduced defects were each caught.

## Existing issues found during the audit

Fixed because they blocked the quality gate:

- `validation/normalization.py` renamed to `validation/identifiers.py`, the
  name the existing test already imported.
- Ruff and formatting findings in existing files, including one import-order
  fix in the notebook.

Reported, not changed:

- `db/__inti__.py` is a misspelling of `__init__.py`.
- `[project.scripts]` points to `researchlens_backend:main`, which does not
  exist.
- `OpenAlexClient.get_works` sends `api_key` twice (harmless).
- `search_institutions` returns an unvalidated dict, unlike `get_works`.
- `ingestions/exceptions.py` is empty.
- `uv sync --locked` removes packages installed outside the lockfile, such as
  the Jupyter kernel. Add `ipykernel` to the `dev` group to keep it.

## Recommended next milestone

Reconciliation engine: compare a `Publication` with its `CrossrefMetadata`
field by field and produce a typed result that classifies each difference
(agreement, precision difference, semantic difference, conflict, missing),
using the four investigated records as its first reference cases. MongoDB
persistence of the canonical models and reconciliation results follows.
