# Frontend integration guide

Everything a frontend needs to use the ResearchLens backend. The JSON examples
are real responses captured from the running application on 2026-12-20; long
lists are shortened and marked with `"…"`.

- Base URL (Docker Compose): `http://127.0.0.1:8000`
- Interactive documentation: `/docs` (Swagger UI), schema: `/openapi.json`
- Format: JSON, UTF-8. Timestamps are ISO 8601 in UTC.
- Authentication: none. The API is meant for a trusted local network.
- CORS: `http://localhost:5173` and `http://localhost:3000` are allowed by
  default; change with `RESEARCHLENS_CORS_ALLOWED_ORIGINS` (a JSON list).
  Allowed methods: GET, POST.

## Endpoints

| Method and path | Purpose |
|---|---|
| `GET /health` | The process is running |
| `GET /ready` | The database is reachable (200) or not (503) |
| `GET /institutions/search?q=` | Ask OpenAlex for institutions by name; stores nothing |
| `GET /institutions` | Institutions that have been ingested |
| `GET /institutions/{institution_id}` | One stored institution, its record count and latest run |
| `POST /ingestions` | Run an ingestion and wait for its report |
| `GET /ingestions` | Ingestion runs, newest first |
| `GET /ingestions/{run_id}` | One run |
| `GET /publications` | Stored work records: filter, search, paginate |
| `GET /publications/{work_id}` | One record with field comparisons, issues, identity conflicts |
| `GET /publications/{work_id}/evidence` | Original and latest source payloads, history |
| `GET /analytics/overview` | Counts and citation statistics |
| `GET /analytics/trends` | Per publication year |
| `GET /analytics/topics` | Most frequent topics |
| `GET /analytics/collaboration` | Collaborating institutions (needs `institution_id`) |
| `GET /analytics/quality` | Cross-source agreement and completeness |
| `GET /works` | Legacy: one raw page from OpenAlex, unverified, unstored |

## Conventions

### Identifiers

- Institution: `I` + digits, e.g. `I91712215` (Saarland University).
- Work record: `W` + digits, e.g. `W4398795509`.
- Run: 32 lowercase hexadecimal characters.

### Pagination

Every list returns the same envelope:

```json
{"items": [], "total": 0, "limit": 25, "offset": 0}
```

`total` is the number of items over all pages for the same filters. Request
the next page with `offset = offset + limit`; stop when
`offset + items.length >= total`. An offset beyond the end returns an empty
`items` with the same `total`.

| List | Default `limit` | Maximum |
|---|---|---|
| `/publications` | 25 | 200 |
| `/ingestions` | 20 | 200 |
| `/institutions` | 50 | 200 |

### Errors

Every non-2xx response has this body:

```json
{
  "error": {
    "code": "not_found",
    "message": "publication W0 is not stored",
    "details": []
  }
}
```

| Status | `code` | Meaning | Suggested UI |
|---|---|---|---|
| 404 | `not_found` | The record, institution or run is not stored; or the path does not exist | "Not found" page |
| 404 | `institution_not_found` | OpenAlex has no such institution (POST /ingestions) | Message next to the form |
| 409 | `ambiguous_institution` | A name matches several institutions; `details` lists them | Let the user choose, resend with `institution_id` |
| 422 | `invalid_request` | A parameter or the body is invalid; `details` has `location` and `message` | Show the message at the field |
| 502 | `source_unavailable` | OpenAlex did not answer usably | "Source unavailable, try again" |
| 503 | `database_unavailable` | MongoDB is not reachable | "Service unavailable", retry later |
| 503 | `service_not_ready` | The application is still starting | Retry shortly |
| 500 | `internal_error` | Unexpected failure; no details are exposed | Generic error |

A validation error (real response, `limit` above the maximum):

```json
{
  "error": {
    "code": "invalid_request",
    "message": "The request is not valid.",
    "details": [
      {
        "location": "body.limit",
        "message": "at most 200 records per request"
      }
    ]
  }
}
```

### Values that are deliberately `null`

`null` always means "unknown", never zero. A citation count of `0` is a known
value. `mean`, `median` and `total` are `null` when no record in the selection
has a known citation count. Rates are `null` when their denominator is 0.
Render `null` as "–" or "unknown", not as 0.

### Reconciliation status values

Used in `reconciliation_status`, in `status` filters and in every count:

| Value | Meaning |
|---|---|
| `match` | OpenAlex and Crossref give the same value |
| `equivalent` | Same after normalisation (e.g. DOI as URL vs bare DOI) |
| `explained_difference` | Different, with evidence for a harmless cause (e.g. online vs print year) |
| `conflict` | Different, no explanation: needs review |
| `missing` | Nothing to compare (no DOI, or not found in Crossref) |
| `invalid` | A value could not be interpreted |
| `retrieval_error` | Crossref could not be reached for this record |

Agreement means the two sources say the same thing. It does not prove that the
value is correct.

## Institutions

`GET /institutions/search?q=Saarland%20University` (`q`: 2 to 200 characters)

```json
{
  "query": "Saarland University",
  "items": [
    {
      "openalex_id": "I91712215",
      "name": "Saarland University",
      "ror": "01jdpyv68",
      "country_code": "DE"
    },
    {
      "openalex_id": "I4405289414",
      "name": "FITT-Institut für Technologietransfer an der Hochschule für Technik und Wirtschaft des Saarlandes gemeinnützige GmbH",
      "ror": "01qz50r94",
      "country_code": "DE"
    }
  ]
}
```

`GET /institutions`

```json
{
  "items": [
    {
      "institution": {
        "openalex_id": "I223822909",
        "name": "Heidelberg University",
        "ror": "038t36y30",
        "country_code": "DE"
      },
      "created_at": "2026-12-20T21:19:14.480000Z",
      "updated_at": "2026-12-20T21:19:14.480000Z",
      "work_records": 20
    },
    {
      "institution": {
        "openalex_id": "I91712215",
        "name": "Saarland University",
        "ror": "01jdpyv68",
        "country_code": "DE"
      },
      "created_at": "2026-12-20T21:17:53.561000Z",
      "updated_at": "2026-12-20T21:18:31.385000Z",
      "work_records": 100
    }
  ],
  "total": 2,
  "limit": 50,
  "offset": 0
}
```

`GET /institutions/I91712215` returns the same fields plus `ingestion_runs`
and `latest_run` (an ingestion run as described below, or `null`). 404 when the
institution has never been ingested.

## Ingestion

`POST /ingestions`

```json
{"institution_id": "I91712215", "from_year": 2024, "limit": 10}
```

| Field | Rules |
|---|---|
| `institution_id` or `institution_name` | Exactly one. A name must identify one institution, otherwise 409 |
| `from_year` | Required, 1900 to 2100 |
| `to_year` | Optional, defaults to `from_year`; at most 30 years |
| `limit` | 1 to 200 per request, default 20 |

The request is synchronous: the response arrives when the run has ended. The
live run of 10 records took 4.6 seconds; larger limits take proportionally
longer (one Crossref request per record). Show a progress indicator and use a generous
client timeout (several minutes for large limits). Do not resubmit on a client
timeout; check `GET /ingestions` instead.

**201 does not mean success.** It means a run was recorded. Read
`run.status`:

| `run.status` | Meaning |
|---|---|
| `completed` | Everything requested was processed |
| `partially_completed` | Some records were stored, then a source or the database failed; `run.error` says why |
| `failed` | Nothing was stored; `run.error` says why |
| `running` | Only visible in `GET /ingestions` while another request is in progress |
| `interrupted` | A run that stopped reporting (e.g. the server was restarted) |

`run.retrieval_stop`: `exhausted` (the source has no more records),
`limit_reached` (stopped at `limit`; `run.available` says how many exist),
`source_error`, `database_error`.

Response (201, header `Location: /ingestions/{run_id}`); `quality` shortened:

```json
{
  "institution": {
    "openalex_id": "I91712215",
    "name": "Saarland University",
    "ror": "01jdpyv68",
    "country_code": "DE"
  },
  "run": {
    "run_id": "b3b099ffe4cd4dee95f590ac72dd0a0b",
    "institution_id": "I91712215",
    "year": 2024,
    "to_year": null,
    "record_limit": 10,
    "status": "completed",
    "started_at": "2026-12-20T21:43:54.385000Z",
    "heartbeat_at": "2026-12-20T21:43:58.495000Z",
    "completed_at": "2026-12-20T21:43:58.501000Z",
    "available": 2531,
    "retrieval_stop": "limit_reached",
    "counters": {
      "retrieved": 10,
      "normalized": 10,
      "processed": 10,
      "inserted": 10,
      "updated": 0,
      "unchanged": 0,
      "duplicates": 0,
      "invalid": 0,
      "persistence_failures": 0,
      "identity_conflicts": 0
    },
    "crossref_outcomes": {
      "retrieved": 10,
      "not_found": 0,
      "error": 0,
      "not_attempted": 0
    },
    "reconciliation_outcomes": {
      "match": 10,
      "equivalent": 0,
      "explained_difference": 0,
      "conflict": 0,
      "missing": 0,
      "invalid": 0,
      "retrieval_error": 0
    },
    "needs_review": 0,
    "rejections": [],
    "duplicate_ids": [],
    "identity_conflicts": [],
    "source_failures": [],
    "error": null
  },
  "quality": {
    "records_processed": 10,
    "records_rejected": 0,
    "records_reconciled": 10,
    "crossref_retrieved": 10,
    "status_counts": {
      "match": 10,
      "equivalent": 0,
      "explained_difference": 0,
      "conflict": 0,
      "missing": 0,
      "invalid": 0,
      "retrieval_error": 0
    },
    "needs_review": 0,
    "…": "…"
  }
}
```

Counter rules, useful for display:
`retrieved = invalid + duplicates + processed + persistence_failures` and
`processed = inserted + updated + unchanged`. `quality` describes the records
of this run only, not the whole database.

Repeating the same request is safe: the second live run reported
`inserted 0, updated 0, unchanged 10`.

A name that matches several institutions (real response, shortened):

```json
{
  "error": {
    "code": "ambiguous_institution",
    "message": "7 institutions match 'Heidelberg University'. Choose one and send its institution_id.",
    "details": [
      {
        "openalex_id": "I223822909",
        "name": "Heidelberg University",
        "ror": "038t36y30",
        "country_code": "DE"
      },
      {
        "openalex_id": "I85384741",
        "name": "Heidelberg University",
        "ror": "04rcqnp59",
        "country_code": "US"
      },
      "…"
    ]
  }
}
```

`GET /ingestions?institution_id=&limit=&offset=` returns a page of runs;
`GET /ingestions/{run_id}` returns one run (the `run` object above).

## Publications

`GET /publications`

| Parameter | Meaning |
|---|---|
| `institution_id` | Records ingested for this institution |
| `year` | One publication year (not together with the range) |
| `from_year`, `to_year` | A range of publication years, either end optional |
| `status` | A reconciliation status |
| `needs_review` | `true` or `false` |
| `has_identity_conflict` | `true` or `false` |
| `search` | 2 to 200 characters: text contained in the title (case-insensitive) or a DOI in any notation |
| `limit`, `offset` | Pagination |

Records are ordered by OpenAlex ID. `GET /publications?institution_id=I91712215&year=2024&limit=3`:

```json
{
  "items": [
    {
      "openalex_id": "W4391629219",
      "doi": "10.1126/sciadv.adj5778",
      "title": "Addressing climate change with behavioral science: A global intervention tournament in 63 countries",
      "publication_year": 2024,
      "publication_date": {
        "year": 2024,
        "month": 2,
        "day": 7
      },
      "publication_type": "article",
      "source_name": "Science Advances",
      "citation_count": 449,
      "author_count": 100,
      "authors": [
        "Madalina Vlasceanu",
        "Kimberly C Doell",
        "Joseph B. Bak-Coleman",
        "Boryana Todorova",
        "Michael Berkebile-Weinberg"
      ],
      "topics": [
        "Climate Change Communication and Perception",
        "Pro-Environmental Behavior and Attitudes",
        "Climate Change Policy and Economics"
      ],
      "institution_ids": [
        "I91712215"
      ],
      "reconciliation_status": "match",
      "needs_review": false,
      "identity_conflicts": 0,
      "updated_at": "2026-12-20T21:43:56.887000Z"
    },
    "…"
  ],
  "total": 10,
  "limit": 3,
  "offset": 0
}
```

A list row has at most five author names; `author_count` is the full number.

`GET /publications/{work_id}`: the complete record. Real response for a record
with a title conflict (authors and topics shortened):

```json
{
  "publication": {
    "openalex_id": "W4398795509",
    "doi": "10.1051/0004-6361/202450810",
    "doi_status": "valid",
    "raw_doi": "https://doi.org/10.1051/0004-6361/202450810",
    "title": "Euclid: I. Overview of the Euclid mission",
    "publication_year": 2025,
    "publication_date": {
      "year": 2025,
      "month": 4,
      "day": 30
    },
    "citation_count": 1577,
    "publication_type": "article",
    "source": {
      "openalex_id": "S205231332",
      "name": "Astronomy and Astrophysics",
      "type": "journal",
      "issn_l": "0004-6361"
    },
    "authors": [
      {
        "openalex_id": "A5105471323",
        "name": "Yannick Mellier",
        "orcid": null,
        "institutions": [
          {
            "openalex_id": "I1294671590",
            "name": "Centre National de la Recherche Scientifique",
            "ror": "02feahw73",
            "country_code": "FR"
          },
          "…"
        ]
      },
      "…"
    ],
    "topics": [
      {
        "openalex_id": "T10095",
        "name": "Cosmology and Gravitation Theories",
        "score": 0.67330002784729,
        "subfield": "Astronomy and Astrophysics",
        "field": "Physics and Astronomy",
        "domain": "Physical Sciences"
      },
      "…"
    ],
    "issues": []
  },
  "institution_ids": [
    "I223822909"
  ],
  "reconciliation_status": "conflict",
  "needs_review": true,
  "identity_conflicts": [],
  "crossref": {
    "source": "crossref",
    "status": "retrieved",
    "detail": null
  },
  "fields": [
    {
      "field": "doi",
      "openalex_value": "https://doi.org/10.1051/0004-6361/202450810",
      "crossref_value": "10.1051/0004-6361/202450810",
      "openalex_normalized": "10.1051/0004-6361/202450810",
      "crossref_normalized": "10.1051/0004-6361/202450810",
      "classification": "equivalent",
      "reason": "The same DOI written in different notation.",
      "evidence": [],
      "needs_review": false
    },
    {
      "field": "title",
      "openalex_value": "Euclid: I. Overview of the Euclid mission",
      "crossref_value": "<i>Euclid</i>",
      "openalex_normalized": "euclid: i. overview of the euclid mission",
      "crossref_normalized": "<i>euclid</i>",
      "classification": "conflict",
      "reason": "The titles differ.",
      "evidence": [
        {
          "source": "derived",
          "description": "Character similarity of the two titles, 0 to 1. Supplementary only: it never decides the classification.",
          "value": "0.259"
        }
      ],
      "needs_review": true
    },
    {
      "field": "publication_year",
      "openalex_value": 2025,
      "crossref_value": 2025,
      "openalex_normalized": 2025,
      "crossref_normalized": 2025,
      "classification": "match",
      "reason": "Both sources give the same publication year.",
      "evidence": [
        {
          "source": "openalex",
          "description": "OpenAlex publication date",
          "value": "2025-04-30"
        },
        {
          "source": "crossref",
          "description": "Crossref published date",
          "value": "2025-04-30"
        },
        {
          "source": "crossref",
          "description": "Crossref online publication date",
          "value": "2025-04-30"
        },
        {
          "source": "crossref",
          "description": "Crossref print publication date",
          "value": "2025-05"
        },
        {
          "source": "crossref",
          "description": "Crossref issued date",
          "value": "2025-04-30"
        }
      ],
      "needs_review": false
    }
  ],
  "quality_issues": [
    {
      "code": "unresolved_conflict",
      "severity": "warning",
      "field": "title",
      "message": "The titles differ."
    }
  ],
  "created_at": "2026-12-20T21:19:16.874000Z",
  "updated_at": "2026-12-20T21:19:16.874000Z",
  "last_seen_at": "2026-12-20T21:19:16.874000Z",
  "first_run_id": "a7a5684ce4664ff499e909fdcd73c161",
  "last_run_id": "a7a5684ce4664ff499e909fdcd73c161"
}
```

- `fields`: one entry per compared field (`doi`, `title`,
  `publication_year`) with both original values, both normalised values, the
  classification and the reason.
- `quality_issues`: `code`, `severity` (`error` or `warning`), `field`,
  `message`.
- `identity_conflicts`: `kind` is `shared_doi` (another work ID has the same
  DOI; see `other_openalex_id`) or `doi_changed` (see `previous_doi`).
- `crossref` is `null` and `fields` is empty for a record stored without
  reconciliation.

`GET /publications/{work_id}/evidence` (raw payloads shortened here):

```json
{
  "openalex_id": "W4398795509",
  "reconciliation": {
    "…": "publication, crossref, crossref_metadata, fields, issues",
    "status": "conflict",
    "needs_review": true
  },
  "sources": [
    {
      "source": "openalex",
      "record_id": "W4398795509",
      "retrieved_at": "2026-12-20T21:19:16.569000Z",
      "raw": "{\"authorships\": [{\"acted_on_behalf_of\": [], \"affiliations\": [{\"institution_ids\": [\"https:/…"
    },
    {
      "source": "crossref",
      "record_id": "10.1051/0004-6361/202450810",
      "retrieved_at": "2026-12-20T21:19:16.868000Z",
      "raw": "{\"DOI\": \"10.1051/0004-6361/202450810\", \"ISSN\": [\"0004-6361\", \"1432-0746\"], \"URL\": \"https:/…"
    }
  ],
  "original_sources": [
    {
      "source": "openalex",
      "record_id": "W4398795509",
      "retrieved_at": "2026-12-20T21:19:16.569000Z",
      "raw": "{\"authorships\": [{\"acted_on_behalf_of\": [], \"affiliations\": [{\"institution_ids\": [\"https:/…"
    },
    "…"
  ],
  "external_evidence": [],
  "history": [
    {
      "recorded_at": "2026-12-20T21:19:16.874000Z",
      "run_id": "a7a5684ce4664ff499e909fdcd73c161",
      "content_hash": "2d341712ec3017b8cf5e7416e6884e9ce0c3496e25ba216f5c8c3a53cf98ded5",
      "doi": "10.1051/0004-6361/202450810",
      "citation_count": 1577,
      "reconciliation_status": "conflict"
    }
  ]
}
```

- `sources`: the latest payload per source. `original_sources`: the payloads
  from the first time the record was stored; never overwritten.
- `raw` is the payload exactly as received, as JSON text: use
  `JSON.parse(raw)`.
- `history`: one entry per stored change, oldest first, at most 50.
- This response can be large (1.3 MB for a paper with thousands of authors).
  Load it only when the user opens the evidence view.

## Analytics

All five endpoints accept the same filters and always describe the same
selection of records as `GET /publications` with those filters:

| Parameter | Meaning |
|---|---|
| `institution_id` | Optional, except for `/analytics/collaboration` where it is required |
| `year` or `from_year`/`to_year` | Publication years |
| `status` | A reconciliation status |
| `exclude_identity_conflicts` | `true` leaves out flagged records; default `false` |

Each response echoes the applied filters in `filters`. Analytics describe the
current database, not a single ingestion run.

`GET /analytics/overview?institution_id=I91712215`

```json
{
  "filters": {
    "institution_id": "I91712215",
    "from_year": null,
    "to_year": null,
    "status": null,
    "exclude_identity_conflicts": false
  },
  "work_records": 110,
  "records_with_identity_conflicts": 0,
  "with_doi": 110,
  "without_doi": 0,
  "citations": {
    "known": 110,
    "unknown": 0,
    "total": 13103,
    "mean": 119.11818181818182,
    "median": 56.0
  },
  "publication_years": 2,
  "first_year": 2024,
  "last_year": 2025,
  "year_unknown": 0
}
```

A work record is a stored OpenAlex work, not a confirmed unique publication.
Show `records_with_identity_conflicts` next to the total when it is above 0.
Totals of two institutions must not be added: a shared record counts for both.

`GET /analytics/trends?institution_id=I91712215`

```json
{
  "filters": {
    "institution_id": "I91712215",
    "from_year": null,
    "to_year": null,
    "status": null,
    "exclude_identity_conflicts": false
  },
  "work_records": 110,
  "year_unknown": 0,
  "years": [
    {
      "year": 2024,
      "work_records": 10,
      "citations": {
        "known": 10,
        "unknown": 0,
        "total": 5075,
        "mean": 507.5,
        "median": 394.5
      }
    },
    {
      "year": 2025,
      "work_records": 100,
      "citations": {
        "known": 100,
        "unknown": 0,
        "total": 8028,
        "mean": 80.28,
        "median": 51.5
      }
    }
  ]
}
```

`citations` in a year row are the citations collected so far by works
*published* in that year. They are not citations received during that year;
label the chart accordingly.

`GET /analytics/topics?institution_id=I91712215&limit=3` (`limit` 1 to 100, default 10)

```json
{
  "filters": {
    "institution_id": "I91712215",
    "from_year": null,
    "to_year": null,
    "status": null,
    "exclude_identity_conflicts": false
  },
  "work_records": 110,
  "records_without_topics": 0,
  "distinct_topics": 212,
  "topics": [
    {
      "openalex_id": "T10028",
      "name": "Topic Modeling",
      "work_records": 13,
      "share": 0.11818181818181818
    },
    {
      "openalex_id": "T10181",
      "name": "Natural Language Processing Techniques",
      "work_records": 11,
      "share": 0.1
    },
    {
      "openalex_id": "T10198",
      "name": "Heart Failure Treatment and Management",
      "work_records": 8,
      "share": 0.07272727272727272
    },
    "…"
  ]
}
```

A record counts once for each of its topics, so the counts add up to more
than `work_records`. `share` = records with the topic / `work_records`.

`GET /analytics/collaboration?institution_id=I91712215&limit=3`

```json
{
  "filters": {
    "institution_id": "I91712215",
    "from_year": null,
    "to_year": null,
    "status": null,
    "exclude_identity_conflicts": false
  },
  "institution_id": "I91712215",
  "work_records": 110,
  "records_with_collaborators": 105,
  "distinct_collaborators": 1053,
  "collaborators": [
    {
      "openalex_id": "I8204097",
      "name": "Ludwig-Maximilians-Universität München",
      "country_code": "DE",
      "shared_work_records": 16
    },
    {
      "openalex_id": "I136199984",
      "name": "Harvard University",
      "country_code": "US",
      "shared_work_records": 15
    },
    {
      "openalex_id": "I7877124",
      "name": "Charité – Universitätsmedizin Berlin",
      "country_code": "DE",
      "shared_work_records": 14
    }
  ]
}
```

`GET /analytics/quality?institution_id=I91712215`

```json
{
  "filters": {
    "institution_id": "I91712215",
    "from_year": null,
    "to_year": null,
    "status": null,
    "exclude_identity_conflicts": false
  },
  "work_records": 110,
  "reconciled": 110,
  "not_reconciled": 0,
  "status_counts": {
    "match": 94,
    "equivalent": 3,
    "explained_difference": 0,
    "conflict": 8,
    "missing": 5,
    "invalid": 0,
    "retrieval_error": 0
  },
  "needs_review": 8,
  "fields": [
    {
      "field": "title",
      "counts": {
        "match": 100,
        "equivalent": 3,
        "explained_difference": 0,
        "conflict": 2,
        "missing": 5,
        "invalid": 0,
        "retrieval_error": 0
      },
      "compared": 105,
      "agreement_rate": 0.9809523809523809,
      "unresolved_rate": 0.01904761904761905
    },
    "…"
  ],
  "crossref": {
    "retrieved": 105,
    "not_found": 5,
    "error": 0,
    "not_attempted": 0
  },
  "missing_metadata": [
    {
      "field": "doi",
      "missing": 0,
      "rate": 0.0
    },
    {
      "field": "title",
      "missing": 0,
      "rate": 0.0
    },
    "…"
  ],
  "identity_conflicts": {
    "records_flagged": 0,
    "records_sharing_doi_now": 0
  },
  "issues": [
    {
      "code": "unresolved_conflict",
      "severity": "warning",
      "records": 8,
      "occurrences": 8
    }
  ]
}
```

- `agreement_rate` = (match + equivalent) / `compared`;
  `unresolved_rate` = conflict / `compared`; `compared` leaves out missing,
  invalid and retrieval errors.
- `missing_metadata[].rate` = records without the field / `work_records`.
- `identity_conflicts.records_flagged` includes past conflicts (flags are
  never removed); `records_sharing_doi_now` is the current situation.

For Heidelberg's 2025 sample, nine `no_institution_association` warnings
come from OpenAlex work-list payloads that stop at 100 authors. Full
single-work OpenAlex responses confirm a Heidelberg-affiliated author later
in every one of those nine lists. They remain in Heidelberg institutional
analytics because the institution-filtered retrieval is justified, while the
saved evidence and quality warning remain unchanged. See
[the ingestion milestone investigation](milestone-ingestion-orchestration.md#heidelberg-affiliation-investigation-20-december-2026).

## Suggested screens and their calls

| Screen | Calls |
|---|---|
| Start / institution picker | `GET /institutions`, `GET /institutions/search?q=` |
| Ingest dialog | `POST /ingestions`; on 409 show `error.details` as choices |
| Dashboard | `/analytics/overview`, `/trends`, `/topics`, `/collaboration`, `/quality` with one shared filter state |
| Publication table | `GET /publications` with filters and pagination |
| Publication detail | `GET /publications/{id}`; evidence tab loads `/evidence` on demand |
| Run history | `GET /ingestions`, `GET /ingestions/{id}` |

Loading and failure states to design for: ingestion in progress (seconds to
minutes), empty database (lists are empty; statistics are `null`), 502 from
the institution search, 503 when the database is down. With the database down
a business endpoint answers after up to 10 seconds (the database operation
timeout), `/ready` after 3 seconds.

## Limitations

- No authentication, rate limiting or user accounts.
- Ingestion is synchronous; there is no progress stream and no cancellation.
  Two simultaneous ingestions of the same institution are not prevented (they
  are safe, because storing is idempotent, but they duplicate work).
- At most 200 records per ingestion request through the API.
- Only DOI, title and publication year are compared with Crossref.
- Title search is a substring match without ranking.
- Ordering is fixed (publications by ID, runs newest first); there is no
  sort parameter.
- Analytics are computed on request and not cached.
- The demonstration data are the first records OpenAlex returned for each
  institution, not a representative sample.
