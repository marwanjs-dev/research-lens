"""Research and data quality statistics over the stored publications.

Everything here describes the *current state of the database*, not one
ingestion run (run statistics live on the run itself). Every method takes the
same ``AnalyticsFilter`` and turns it into one selection query, so all
numbers of one request describe exactly the same set of records.

Definitions that are easy to get wrong
--------------------------------------
Work record     One stored OpenAlex work ID. Two work IDs that share a DOI
                are two work records and are flagged as an identity conflict;
                they may be the same publication. Counts are therefore counts
                of work records, not of confirmed unique publications.
Unknown         A citation count of null is unknown. It is never treated as
                0: it is left out of totals, and the mean and median divide by
                the number of *known* counts only. With no known count the
                total, mean and median are null.
Institutions    A publication shared by two institutions belongs to both, so
                per-institution counts must not be added up to a global count.
Citations/year  Citations are grouped by the year a work was *published*. It
                is the citations those works have today, not the citations
                received during that year.
Agreement       Two sources agreeing does not make a value true; both can be
                wrong in the same way. Rates describe cross-source agreement.
"""

from statistics import median

from pydantic import Field
from pymongo.database import Database

from researchlens_backend.db.indexes import PUBLICATIONS
from researchlens_backend.db.mongodb import Document
from researchlens_backend.models.publication import CanonicalModel
from researchlens_backend.reconciliation.models import (
    CLASSIFICATIONS,
    Classification,
    ClassificationCounts,
    FieldSummary,
    IssueCount,
)
from researchlens_backend.repositories.models import (
    CrossrefOutcomes,
    PublicationFilter,
)
from researchlens_backend.repositories.publications import build_query

FIELDS = ("doi", "title", "publication_year")
MAX_RANKING = 100


class AnalyticsFilter(CanonicalModel):
    """Which work records to analyse. An empty filter means all of them.

    ``exclude_identity_conflicts`` leaves out every record that carries an
    identity conflict (for example both of two work IDs sharing one DOI). It
    is off by default, so the default counts are plain work-record counts.
    """

    institution_id: str | None = None
    from_year: int | None = None
    to_year: int | None = None
    status: Classification | None = None
    exclude_identity_conflicts: bool = False


class CitationStatistics(CanonicalModel):
    """Citation figures over the records whose citation count is known."""

    known: int
    unknown: int
    total: int | None
    mean: float | None
    median: float | None


class Overview(CanonicalModel):
    filters: AnalyticsFilter
    work_records: int
    records_with_identity_conflicts: int
    with_doi: int
    without_doi: int
    citations: CitationStatistics
    publication_years: int
    first_year: int | None
    last_year: int | None
    year_unknown: int


class YearStatistics(CanonicalModel):
    year: int
    work_records: int
    citations: CitationStatistics


class Trends(CanonicalModel):
    """Per publication year, oldest first; records without a year are counted apart."""

    filters: AnalyticsFilter
    work_records: int
    year_unknown: int
    years: tuple[YearStatistics, ...]


class TopicCount(CanonicalModel):
    openalex_id: str
    name: str | None
    work_records: int
    share: float = Field(description="work_records / selected work records")


class Topics(CanonicalModel):
    """Most frequent topics.

    A work record counts once for *each* of its topics (OpenAlex assigns up
    to three), so the topic counts add up to more than the number of records.
    """

    filters: AnalyticsFilter
    work_records: int
    records_without_topics: int
    distinct_topics: int
    topics: tuple[TopicCount, ...]


class Collaborator(CanonicalModel):
    openalex_id: str
    name: str | None
    country_code: str | None
    shared_work_records: int


class Collaboration(CanonicalModel):
    """Institutions appearing in author affiliations next to ``institution_id``.

    Based on the affiliations OpenAlex lists on each work. The institution
    itself is never one of its own collaborators.
    """

    filters: AnalyticsFilter
    institution_id: str
    work_records: int
    records_with_collaborators: int
    distinct_collaborators: int
    collaborators: tuple[Collaborator, ...]


class MissingField(CanonicalModel):
    field: str
    missing: int
    rate: float | None = Field(description="missing / selected work records")


class IdentityConflictSummary(CanonicalModel):
    """``records_flagged``: a conflict was recorded at some point and never
    cleared (flags are not removed automatically). ``records_sharing_doi_now``:
    another stored work record carries the same DOI at this moment."""

    records_flagged: int
    records_sharing_doi_now: int


class QualitySummary(CanonicalModel):
    """Reconciliation and data quality of the selected records, as stored now.

    ``status_counts`` are mutually exclusive and add up to ``reconciled``.
    "explained_difference" (a difference with evidence for its cause) and
    "conflict" (unresolved) are separate; "missing" and "retrieval_error"
    mean there was nothing to compare and count neither as agreement nor as
    disagreement. Field rates use ``compared`` as denominator.
    """

    filters: AnalyticsFilter
    work_records: int
    reconciled: int
    not_reconciled: int
    status_counts: ClassificationCounts
    needs_review: int
    fields: tuple[FieldSummary, ...]
    crossref: CrossrefOutcomes
    missing_metadata: tuple[MissingField, ...]
    identity_conflicts: IdentityConflictSummary
    issues: tuple[IssueCount, ...]


_KNOWN_CITATIONS = {"$isNumber": "$publication.citation_count"}
_HAS_CONFLICT = {"$gt": [{"$size": {"$ifNull": ["$identity_conflicts", []]}}, 0]}
_MISSING: dict[str, Document] = {
    "doi": {"$eq": ["$publication.doi", None]},
    "title": {"$eq": ["$publication.title", None]},
    "publication_year": {"$eq": ["$publication.publication_year", None]},
    "publication_date": {"$eq": ["$publication.publication_date", None]},
    "source": {"$eq": ["$publication.source", None]},
    "authors": {"$eq": [{"$size": "$publication.authors"}, 0]},
    "topics": {"$eq": [{"$size": "$publication.topics"}, 0]},
    "citation_count": {"$not": [_KNOWN_CITATIONS]},
}


def _count_if(condition: Document) -> Document:
    return {"$sum": {"$cond": [condition, 1, 0]}}


def selection(filters: AnalyticsFilter) -> Document:
    """The one MongoDB query every statistic of a request is computed over."""
    return build_query(
        PublicationFilter(
            institution_id=filters.institution_id,
            from_year=filters.from_year,
            to_year=filters.to_year,
            status=filters.status,
            has_identity_conflict=False if filters.exclude_identity_conflicts else None,
        )
    )


def _citations(counts: list[int], unknown: int) -> CitationStatistics:
    """Statistics of the known counts; null where nothing is known."""
    if not counts:
        return CitationStatistics(
            known=0, unknown=unknown, total=None, mean=None, median=None
        )
    return CitationStatistics(
        known=len(counts),
        unknown=unknown,
        total=sum(counts),
        mean=sum(counts) / len(counts),
        median=float(median(counts)),
    )


class AnalyticsService:
    def __init__(self, database: Database[Document]) -> None:
        self._publications = database[PUBLICATIONS]

    def _aggregate(self, filters: AnalyticsFilter, *stages: Document) -> list[Document]:
        pipeline = [{"$match": selection(filters)}, *stages]
        return list(self._publications.aggregate(pipeline))

    def overview(self, filters: AnalyticsFilter | None = None) -> Overview:
        filters = filters or AnalyticsFilter()
        rows = self._aggregate(
            filters,
            {
                "$group": {
                    "_id": "$publication.publication_year",
                    "records": {"$sum": 1},
                    "with_doi": _count_if({"$ne": ["$publication.doi", None]}),
                    "conflicts": _count_if(_HAS_CONFLICT),
                    "citations": {"$push": "$publication.citation_count"},
                }
            },
        )
        records = sum(row["records"] for row in rows)
        with_doi = sum(row["with_doi"] for row in rows)
        all_counts = [count for row in rows for count in row["citations"]]
        known = [count for count in all_counts if count is not None]
        years = sorted(row["_id"] for row in rows if row["_id"] is not None)
        return Overview(
            filters=filters,
            work_records=records,
            records_with_identity_conflicts=sum(row["conflicts"] for row in rows),
            with_doi=with_doi,
            without_doi=records - with_doi,
            citations=_citations(known, len(all_counts) - len(known)),
            publication_years=len(years),
            first_year=years[0] if years else None,
            last_year=years[-1] if years else None,
            year_unknown=sum(row["records"] for row in rows if row["_id"] is None),
        )

    def trends(self, filters: AnalyticsFilter | None = None) -> Trends:
        filters = filters or AnalyticsFilter()
        rows = self._aggregate(
            filters,
            {
                "$group": {
                    "_id": "$publication.publication_year",
                    "records": {"$sum": 1},
                    "citations": {"$push": "$publication.citation_count"},
                }
            },
        )
        years = []
        for row in sorted(
            (row for row in rows if row["_id"] is not None), key=lambda row: row["_id"]
        ):
            known = [count for count in row["citations"] if count is not None]
            years.append(
                YearStatistics(
                    year=row["_id"],
                    work_records=row["records"],
                    citations=_citations(known, row["records"] - len(known)),
                )
            )
        return Trends(
            filters=filters,
            work_records=sum(row["records"] for row in rows),
            year_unknown=sum(row["records"] for row in rows if row["_id"] is None),
            years=tuple(years),
        )

    def topics(self, filters: AnalyticsFilter | None = None, limit: int = 10) -> Topics:
        filters = filters or AnalyticsFilter()
        _check_limit(limit)
        total = self._publications.count_documents(selection(filters))
        without = self._publications.count_documents(
            {**selection(filters), "publication.topics": {"$size": 0}}
        )
        rows = self._aggregate(
            filters,
            {"$unwind": "$publication.topics"},
            {
                "$group": {
                    "_id": "$publication.topics.openalex_id",
                    "name": {"$first": "$publication.topics.name"},
                    # A set of record IDs, so a topic listed twice on one
                    # record still counts that record once.
                    "records": {"$addToSet": "$_id"},
                }
            },
            {"$project": {"name": 1, "records": {"$size": "$records"}}},
            {"$sort": {"records": -1, "_id": 1}},
        )
        return Topics(
            filters=filters,
            work_records=total,
            records_without_topics=without,
            distinct_topics=len(rows),
            topics=tuple(
                TopicCount(
                    openalex_id=row["_id"],
                    name=row["name"],
                    work_records=row["records"],
                    share=row["records"] / total,
                )
                for row in rows[:limit]
            ),
        )

    def collaboration(self, filters: AnalyticsFilter, limit: int = 10) -> Collaboration:
        """Collaborators of ``filters.institution_id``, which is required."""
        institution_id = filters.institution_id
        if institution_id is None:
            raise ValueError("collaboration needs an institution_id")
        _check_limit(limit)
        total = self._publications.count_documents(selection(filters))
        others: list[Document] = [
            {"$unwind": "$publication.authors"},
            {"$unwind": "$publication.authors.institutions"},
            {
                "$match": {
                    "publication.authors.institutions.openalex_id": {
                        "$ne": institution_id
                    }
                }
            },
        ]
        rows = self._aggregate(
            filters,
            *others,
            {
                "$group": {
                    "_id": "$publication.authors.institutions.openalex_id",
                    "name": {"$max": "$publication.authors.institutions.name"},
                    "country": {
                        "$max": "$publication.authors.institutions.country_code"
                    },
                    # Several authors from one institution on one paper are
                    # one shared record, not several.
                    "records": {"$addToSet": "$_id"},
                }
            },
            {"$project": {"name": 1, "country": 1, "records": {"$size": "$records"}}},
            {"$sort": {"records": -1, "_id": 1}},
        )
        collaborative = self._aggregate(
            filters, *others, {"$group": {"_id": "$_id"}}, {"$count": "records"}
        )
        return Collaboration(
            filters=filters,
            institution_id=institution_id,
            work_records=total,
            records_with_collaborators=(
                collaborative[0]["records"] if collaborative else 0
            ),
            distinct_collaborators=len(rows),
            collaborators=tuple(
                Collaborator(
                    openalex_id=row["_id"],
                    name=row["name"],
                    country_code=row["country"],
                    shared_work_records=row["records"],
                )
                for row in rows[:limit]
            ),
        )

    def quality(self, filters: AnalyticsFilter | None = None) -> QualitySummary:
        filters = filters or AnalyticsFilter()
        totals = self._aggregate(
            filters,
            {
                "$group": {
                    "_id": None,
                    "records": {"$sum": 1},
                    "needs_review": _count_if(
                        {"$eq": ["$reconciliation.needs_review", True]}
                    ),
                    "flagged": _count_if(_HAS_CONFLICT),
                    **{
                        f"missing_{name}": _count_if(condition)
                        for name, condition in _MISSING.items()
                    },
                }
            },
        )
        summary: Document = totals[0] if totals else {"records": 0}
        records: int = summary["records"]

        statuses = {
            row["_id"]: row["records"]
            for row in self._aggregate(
                filters,
                {"$group": {"_id": "$reconciliation.status", "records": {"$sum": 1}}},
            )
        }
        not_reconciled = statuses.pop(None, 0)
        crossref = {
            row["_id"]: row["records"]
            for row in self._aggregate(
                filters,
                {"$match": {"reconciliation": {"$ne": None}}},
                {
                    "$group": {
                        "_id": "$reconciliation.crossref.status",
                        "records": {"$sum": 1},
                    }
                },
            )
        }
        field_counts: dict[str, dict[str, int]] = {name: {} for name in FIELDS}
        for row in self._aggregate(
            filters,
            {"$unwind": "$reconciliation.fields"},
            {
                "$group": {
                    "_id": {
                        "field": "$reconciliation.fields.field",
                        "classification": "$reconciliation.fields.classification",
                    },
                    "records": {"$sum": 1},
                }
            },
        ):
            field_counts.setdefault(row["_id"]["field"], {})[
                row["_id"]["classification"]
            ] = row["records"]
        issues = self._aggregate(
            filters,
            {"$unwind": "$reconciliation.issues"},
            {
                "$group": {
                    "_id": {
                        "code": "$reconciliation.issues.code",
                        "severity": "$reconciliation.issues.severity",
                    },
                    "occurrences": {"$sum": 1},
                    "records": {"$addToSet": "$_id"},
                }
            },
            {"$project": {"occurrences": 1, "records": {"$size": "$records"}}},
            {"$sort": {"_id.severity": 1, "_id.code": 1}},
        )
        return QualitySummary(
            filters=filters,
            work_records=records,
            reconciled=records - not_reconciled,
            not_reconciled=not_reconciled,
            status_counts=ClassificationCounts(**statuses),
            needs_review=summary.get("needs_review", 0),
            fields=tuple(
                _field_summary(name, counts) for name, counts in field_counts.items()
            ),
            crossref=CrossrefOutcomes(**crossref),
            missing_metadata=tuple(
                MissingField(
                    field=name,
                    missing=summary.get(f"missing_{name}", 0),
                    rate=summary.get(f"missing_{name}", 0) / records
                    if records
                    else None,
                )
                for name in _MISSING
            ),
            identity_conflicts=IdentityConflictSummary(
                records_flagged=summary.get("flagged", 0),
                records_sharing_doi_now=self._sharing_a_doi(filters),
            ),
            issues=tuple(
                IssueCount(
                    code=row["_id"]["code"],
                    severity=row["_id"]["severity"],
                    records=row["records"],
                    occurrences=row["occurrences"],
                )
                for row in issues
            ),
        )

    def _sharing_a_doi(self, filters: AnalyticsFilter) -> int:
        """Selected records whose DOI is carried by another stored record now.

        The other record need not be part of the selection: a duplicate is a
        duplicate whichever institution it was ingested for.
        """
        shared = [
            row["_id"]
            for row in self._publications.aggregate(
                [
                    {"$match": {"publication.doi": {"$gt": ""}}},
                    {"$group": {"_id": "$publication.doi", "records": {"$sum": 1}}},
                    {"$match": {"records": {"$gt": 1}}},
                ]
            )
        ]
        if not shared:
            return 0
        return self._publications.count_documents(
            {"$and": [selection(filters), {"publication.doi": {"$in": shared}}]}
        )


def _field_summary(name: str, tally: dict[str, int]) -> FieldSummary:
    """Same formulas as the ingestion quality report (reconciliation/report.py)."""
    counts = ClassificationCounts(**{key: tally.get(key, 0) for key in CLASSIFICATIONS})
    agreed = counts.match + counts.equivalent
    compared = agreed + counts.explained_difference + counts.conflict
    return FieldSummary(
        field=name,
        counts=counts,
        compared=compared,
        agreement_rate=agreed / compared if compared else None,
        unresolved_rate=counts.conflict / compared if compared else None,
    )


def _check_limit(limit: int) -> None:
    if not 1 <= limit <= MAX_RANKING:
        raise ValueError(f"limit must be between 1 and {MAX_RANKING}")
