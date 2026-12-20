from typing import Literal

from researchlens_backend.models.partial_date import PartialDate
from researchlens_backend.models.publication import CanonicalModel, DataIssue

RetrievalStatus = Literal["retrieved", "not_found", "error", "not_attempted"]


class SourceRetrieval(CanonicalModel):
    """What happened when a record was requested from a source.

    This is about availability, not content: "not_found" means the source
    answered and has no such record, "error" means no usable answer arrived,
    and "not_attempted" means there was nothing to look up (no valid DOI).
    """

    source: str
    status: RetrievalStatus
    detail: str | None = None


class ExternalEvidence(CanonicalModel):
    """What a third source says about a DOI. Used as evidence, never as truth.

    ``electronic_date`` is when the article first appeared online and
    ``issue_date`` is the date of the journal issue it was assigned to.
    """

    doi: str
    source: str
    record_id: str | None = None
    title: str | None = None
    electronic_date: PartialDate | None = None
    issue_date: PartialDate | None = None
    issues: tuple[DataIssue, ...] = ()
