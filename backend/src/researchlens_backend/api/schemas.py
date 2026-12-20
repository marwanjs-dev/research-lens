"""Response and request shapes that exist only for the HTTP API."""

from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from researchlens_backend.models import (
    Institution,
    PartialDate,
    Publication,
    SourceRetrieval,
)
from researchlens_backend.models.publication import CanonicalModel
from researchlens_backend.reconciliation.models import (
    Classification,
    FieldComparison,
    QualityIssue,
    ReconciliationResult,
)
from researchlens_backend.repositories import (
    IdentityConflict,
    IngestionRun,
    StoredInstitution,
    StoredPublication,
)

AUTHORS_IN_SUMMARY = 5


class Page[T](CanonicalModel):
    """One page of a list. ``total`` counts all pages for the same filters."""

    items: tuple[T, ...]
    total: int
    limit: int
    offset: int


class InstitutionSearch(CanonicalModel):
    """Institutions OpenAlex offers for a name, best match first."""

    query: str
    items: tuple[Institution, ...]


class InstitutionOverview(CanonicalModel):
    """A stored institution and how many work records it currently has."""

    institution: Institution
    created_at: AwareDatetime
    updated_at: AwareDatetime
    work_records: int

    @classmethod
    def build(cls, stored: StoredInstitution, work_records: int) -> Self:
        return cls(
            institution=stored.institution,
            created_at=stored.created_at,
            updated_at=stored.updated_at,
            work_records=work_records,
        )


class InstitutionDetail(InstitutionOverview):
    ingestion_runs: int
    latest_run: IngestionRun | None


class IngestionCreate(BaseModel):
    """Start an ingestion for exactly one institution, given by ID or by name."""

    model_config = ConfigDict(extra="forbid")

    institution_id: str | None = Field(
        default=None, max_length=100, examples=["I91712215"]
    )
    institution_name: str | None = Field(default=None, min_length=2, max_length=200)
    from_year: int = Field(ge=1900, le=2100, examples=[2025])
    to_year: int | None = Field(default=None, ge=1900, le=2100)
    limit: int = Field(default=20, ge=1, examples=[20])

    @model_validator(mode="after")
    def _one_institution(self) -> Self:
        if (self.institution_id is None) == (self.institution_name is None):
            raise ValueError("give either institution_id or institution_name")
        return self


class PublicationSummary(CanonicalModel):
    """A list row. The full record is at ``/publications/{openalex_id}``."""

    openalex_id: str
    doi: str | None
    title: str | None
    publication_year: int | None
    publication_date: PartialDate | None
    publication_type: str | None
    source_name: str | None
    citation_count: int | None
    author_count: int
    authors: tuple[str, ...]
    topics: tuple[str, ...]
    institution_ids: tuple[str, ...]
    reconciliation_status: Classification | None
    needs_review: bool
    identity_conflicts: int
    updated_at: AwareDatetime

    @classmethod
    def build(cls, stored: StoredPublication) -> Self:
        publication = stored.publication
        names = [author.name for author in publication.authors if author.name]
        return cls(
            openalex_id=publication.openalex_id,
            doi=publication.doi,
            title=publication.title,
            publication_year=publication.publication_year,
            publication_date=publication.publication_date,
            publication_type=publication.publication_type,
            source_name=publication.source.name if publication.source else None,
            citation_count=publication.citation_count,
            author_count=len(publication.authors),
            authors=tuple(names[:AUTHORS_IN_SUMMARY]),
            topics=tuple(topic.name for topic in publication.topics if topic.name),
            institution_ids=stored.institution_ids,
            reconciliation_status=stored.reconciliation_status,
            needs_review=stored.needs_review,
            identity_conflicts=len(stored.identity_conflicts),
            updated_at=stored.updated_at,
        )


class PublicationDetail(CanonicalModel):
    """A stored work record with its field-level comparison against Crossref.

    ``crossref`` is null and ``fields`` empty when the record was stored
    without reconciliation.
    """

    publication: Publication
    institution_ids: tuple[str, ...]
    reconciliation_status: Classification | None
    needs_review: bool
    identity_conflicts: tuple[IdentityConflict, ...]
    crossref: SourceRetrieval | None
    fields: tuple[FieldComparison, ...]
    quality_issues: tuple[QualityIssue, ...]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    last_seen_at: AwareDatetime
    first_run_id: str | None
    last_run_id: str | None

    @classmethod
    def build(
        cls, stored: StoredPublication, reconciliation: ReconciliationResult | None
    ) -> Self:
        return cls(
            publication=stored.publication,
            institution_ids=stored.institution_ids,
            reconciliation_status=stored.reconciliation_status,
            needs_review=stored.needs_review,
            identity_conflicts=stored.identity_conflicts,
            crossref=reconciliation.crossref if reconciliation else None,
            fields=reconciliation.fields if reconciliation else (),
            quality_issues=reconciliation.issues if reconciliation else (),
            created_at=stored.created_at,
            updated_at=stored.updated_at,
            last_seen_at=stored.last_seen_at,
            first_run_id=stored.first_run_id,
            last_run_id=stored.last_run_id,
        )
