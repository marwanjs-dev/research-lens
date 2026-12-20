from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from researchlens_backend.models.partial_date import PartialDate

DoiStatus = Literal["valid", "missing", "invalid"]


class CanonicalModel(BaseModel):
    """Immutable, strictly typed base: no coercion and no unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class DataIssue(CanonicalModel):
    """A source value that was present but unusable, kept as evidence.

    Absent values are not issues: they are simply None on the model.
    """

    field: str
    problem: str
    raw_value: str | None = None


class Institution(CanonicalModel):
    openalex_id: str
    name: str | None = None
    ror: str | None = None
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


class Author(CanonicalModel):
    """An author as credited on one publication, with affiliations at that time."""

    openalex_id: str | None = None
    name: str | None = None
    orcid: str | None = None
    institutions: tuple[Institution, ...] = ()


class Topic(CanonicalModel):
    openalex_id: str
    name: str | None = None
    score: float | None = Field(default=None, ge=0, le=1)
    subfield: str | None = None
    field: str | None = None
    domain: str | None = None


class Source(CanonicalModel):
    """The journal, repository or proceedings a publication appeared in."""

    openalex_id: str | None = None
    name: str | None = None
    type: str | None = None
    issn_l: str | None = None


class Publication(CanonicalModel):
    """A scholarly work as described by OpenAlex.

    None always means "unknown"; a citation count of 0 is a real value.
    """

    openalex_id: str
    doi: str | None = None
    doi_status: DoiStatus
    raw_doi: str | None = None
    title: str | None = None
    publication_year: int | None = Field(default=None, ge=1, le=9999)
    publication_date: PartialDate | None = None
    citation_count: int | None = Field(default=None, ge=0)
    publication_type: str | None = None
    source: Source | None = None
    authors: tuple[Author, ...] = ()
    topics: tuple[Topic, ...] = ()
    issues: tuple[DataIssue, ...] = ()

    @model_validator(mode="after")
    def _check_doi_status(self) -> Self:
        if (self.doi is not None) != (self.doi_status == "valid"):
            raise ValueError("doi must be set exactly when doi_status is 'valid'")
        return self
