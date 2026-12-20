"""Typed inputs and outputs of the repositories.

Callers exchange these models with the repositories and never see MongoDB
documents, ``_id`` fields or driver types.
"""

import hashlib
import json
from typing import Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from researchlens_backend.models import (
    ExternalEvidence,
    Institution,
    Publication,
)
from researchlens_backend.models.publication import CanonicalModel
from researchlens_backend.reconciliation.models import (
    Classification,
    ClassificationCounts,
    ReconciliationResult,
)

UpsertAction = Literal["inserted", "updated", "unchanged"]
ConflictKind = Literal["shared_doi", "doi_changed"]
RunStatus = Literal[
    "running", "completed", "partially_completed", "failed", "interrupted"
]
RetrievalStop = Literal["exhausted", "limit_reached", "source_error", "database_error"]


class SourceRecord(CanonicalModel):
    """The original payload one source returned, kept as evidence.

    ``raw`` is the payload as canonical JSON text (sorted keys). Text is used
    instead of a nested document so the payload is preserved exactly: MongoDB
    restricts field names, and API payloads may contain keys it would reject.
    """

    source: str
    record_id: str | None = None
    retrieved_at: AwareDatetime | None = None
    raw: str

    @classmethod
    def from_payload(
        cls,
        source: str,
        payload: object,
        *,
        record_id: str | None = None,
        retrieved_at: AwareDatetime | None = None,
    ) -> Self:
        """Wrap a decoded API payload."""
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return cls(
            source=source, record_id=record_id, retrieved_at=retrieved_at, raw=raw
        )

    @property
    def sha256(self) -> str:
        """Fingerprint of the payload; equal payloads have equal fingerprints."""
        return hashlib.sha256(self.raw.encode("utf-8")).hexdigest()

    def payload(self) -> object:
        """The payload decoded back into Python objects."""
        return json.loads(self.raw)


class PublicationRecord(CanonicalModel):
    """Everything known about one publication at the time it is stored."""

    publication: Publication
    reconciliation: ReconciliationResult | None = None
    sources: tuple[SourceRecord, ...] = ()
    external_evidence: tuple[ExternalEvidence, ...] = ()

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        if (
            self.reconciliation is not None
            and self.reconciliation.publication != self.publication
        ):
            raise ValueError("reconciliation describes a different publication")
        names = [record.source for record in self.sources]
        if len(names) != len(set(names)):
            raise ValueError("at most one record per source")
        return self


class IdentityConflict(CanonicalModel):
    """Evidence that two identifiers disagree about which work this is.

    ``shared_doi``: another OpenAlex work ID carries the same DOI.
    ``doi_changed``: this work ID arrived with a different DOI than before.
    Conflicts are recorded and flagged for review; records are never merged.
    """

    kind: ConflictKind
    openalex_id: str
    doi: str
    other_openalex_id: str | None = None
    previous_doi: str | None = None


class PublicationVersion(CanonicalModel):
    """One entry of a publication's change history."""

    recorded_at: AwareDatetime
    run_id: str | None
    content_hash: str
    doi: str | None
    citation_count: int | None
    reconciliation_status: Classification | None


class StoredPublication(CanonicalModel):
    """A publication as stored, without its (large) evidence."""

    publication: Publication
    institution_ids: tuple[str, ...]
    reconciliation_status: Classification | None
    needs_review: bool
    identity_conflicts: tuple[IdentityConflict, ...]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    last_seen_at: AwareDatetime
    first_run_id: str | None
    last_run_id: str | None


class PublicationEvidence(CanonicalModel):
    """Why a stored publication looks the way it does.

    ``original_sources`` are the payloads from the first time the publication
    was stored and are never overwritten; ``sources`` are the latest ones.
    """

    openalex_id: str
    reconciliation: ReconciliationResult | None
    sources: tuple[SourceRecord, ...]
    original_sources: tuple[SourceRecord, ...]
    external_evidence: tuple[ExternalEvidence, ...]
    history: tuple[PublicationVersion, ...]


class UpsertOutcome(CanonicalModel):
    """What storing one publication did."""

    openalex_id: str
    action: UpsertAction
    conflicts: tuple[IdentityConflict, ...] = ()


class PublicationFilter(CanonicalModel):
    """Filters shared by listing and counting, so both always agree."""

    institution_id: str | None = None
    year: int | None = None
    from_year: int | None = None
    to_year: int | None = None
    status: Classification | None = None
    needs_review: bool | None = None
    has_identity_conflict: bool | None = None
    # Case-insensitive text contained in the title, or a DOI in any notation.
    search: str | None = None


class StoredInstitution(CanonicalModel):
    institution: Institution
    created_at: AwareDatetime
    updated_at: AwareDatetime


class IngestionCounters(CanonicalModel):
    """Counts of one ingestion run.

    Every retrieved record ends in exactly one of four places:

        retrieved = invalid + duplicates + processed + persistence_failures

    and every processed (stored) record had exactly one storage outcome:

        processed = inserted + updated + unchanged

    ``normalized`` (= retrieved - invalid) and ``identity_conflicts`` (stored
    records of this run that carry a conflict) are diagnostic counts that
    overlap the others; do not add them to anything.
    """

    retrieved: int = Field(default=0, ge=0)
    normalized: int = Field(default=0, ge=0)
    processed: int = Field(default=0, ge=0)
    inserted: int = Field(default=0, ge=0)
    updated: int = Field(default=0, ge=0)
    unchanged: int = Field(default=0, ge=0)
    duplicates: int = Field(default=0, ge=0)
    invalid: int = Field(default=0, ge=0)
    persistence_failures: int = Field(default=0, ge=0)
    identity_conflicts: int = Field(default=0, ge=0)


class CrossrefOutcomes(CanonicalModel):
    """How the Crossref lookup ended for each stored record of a run.

    Mutually exclusive; the four counts add up to ``processed``.
    """

    retrieved: int = Field(default=0, ge=0)
    not_found: int = Field(default=0, ge=0)
    error: int = Field(default=0, ge=0)
    not_attempted: int = Field(default=0, ge=0)


class Rejection(CanonicalModel):
    """A retrieved record that could not be turned into a publication."""

    identifier: str | None = None
    reason: str


class SourceFailure(CanonicalModel):
    """An external API call that did not produce a usable answer."""

    source: str
    identifier: str | None = None
    detail: str | None = None


class IngestionRun(CanonicalModel):
    """One ingestion: what was asked for and what happened.

    ``year`` to ``to_year`` is the requested publication period (``to_year``
    is None for a single year). ``available`` is how many records the source
    reported for the request; ``retrieval_stop`` says why retrieval ended, so
    a deliberately limited run ("limit_reached") is distinguishable from an
    incomplete one ("source_error", "database_error").
    """

    run_id: str
    institution_id: str
    year: int | None
    to_year: int | None = None
    record_limit: int | None
    status: RunStatus
    started_at: AwareDatetime
    heartbeat_at: AwareDatetime | None = None
    completed_at: AwareDatetime | None
    available: int | None = None
    retrieval_stop: RetrievalStop | None = None
    counters: IngestionCounters
    crossref_outcomes: CrossrefOutcomes = CrossrefOutcomes()
    reconciliation_outcomes: ClassificationCounts = ClassificationCounts()
    needs_review: int = 0
    rejections: tuple[Rejection, ...] = ()
    duplicate_ids: tuple[str, ...]
    identity_conflicts: tuple[IdentityConflict, ...]
    source_failures: tuple[SourceFailure, ...]
    error: str | None
