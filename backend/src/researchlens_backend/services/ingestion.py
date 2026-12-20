"""End-to-end ingestion: OpenAlex -> Crossref -> reconciliation -> MongoDB.

The service only coordinates. HTTP lives in the clients, cleaning in
``normalization``, comparison in ``reconciliation`` and storage in the
repositories. It is used unchanged by the command line and by the API.

Run status
----------
completed            retrieval finished (source exhausted or the requested
                     limit reached), every usable record was stored and every
                     Crossref lookup got an answer
partially_completed  something was stored, but retrieval or storage stopped
                     early, or at least one Crossref lookup failed
failed               nothing was stored
interrupted          the process stopped without recording an end (set later
                     by IngestionRunRepository.interrupt_stale)

Rejected (invalid) records and missing DOIs are properties of the source
data, not failures of the run; they are counted but do not change the status.
Failures before a run exists (unknown institution, OpenAlex unreachable while
resolving it) raise an IngestionError and store nothing.
"""

import logging
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Self

import httpx
from pydantic import Field, ValidationError, field_validator, model_validator
from pymongo.database import Database
from pymongo.errors import PyMongoError

from researchlens_backend.core.config import Settings
from researchlens_backend.db.mongodb import Document
from researchlens_backend.ingestions.crossref import CrossrefClient
from researchlens_backend.ingestions.exceptions import PaginationError
from researchlens_backend.ingestions.models import OpenAlexWorksPage
from researchlens_backend.ingestions.openalex import OpenAlexClient
from researchlens_backend.models import (
    CrossrefMetadata,
    Institution,
    Publication,
    SourceRetrieval,
)
from researchlens_backend.models.publication import CanonicalModel
from researchlens_backend.normalization import (
    NormalizationError,
    normalize_crossref,
    normalize_openalex,
    normalize_openalex_institution,
)
from researchlens_backend.reconciliation import (
    IngestionScope,
    QualityReport,
    ReconciliationResult,
    build_quality_report,
    reconcile_publication,
)
from researchlens_backend.reconciliation.models import ClassificationCounts
from researchlens_backend.repositories import (
    CrossrefOutcomes,
    IngestionCounters,
    IngestionRun,
    IngestionRunRepository,
    InstitutionRepository,
    PublicationRecord,
    PublicationRepository,
    Rejection,
    RetrievalStop,
    SourceFailure,
    SourceRecord,
)
from researchlens_backend.repositories._documents import utc_now
from researchlens_backend.validation.identifiers import normalize_openalex_id

logger = logging.getLogger(__name__)

MAX_RECORDS = 500
MAX_YEAR_SPAN = 30
OPENALEX_PAGE_SIZE = 100

# What can go wrong while talking to a source after the client's own retries.
SOURCE_ERRORS = (httpx.HTTPError, ValidationError, ValueError, PaginationError)


class IngestionError(Exception):
    """Ingestion could not start; nothing was stored."""


class InstitutionNotFoundError(IngestionError):
    """OpenAlex has no institution for the request."""


class AmbiguousInstitutionError(IngestionError):
    """A name matched several institutions; the caller must choose one."""

    def __init__(self, query: str, candidates: Sequence[Institution]) -> None:
        super().__init__(f"{len(candidates)} institutions match {query!r}")
        self.candidates = tuple(candidates)


class SourceUnavailableError(IngestionError):
    """A source API did not give a usable answer."""


class IngestionRequest(CanonicalModel):
    """What to ingest: one institution, a range of years, at most ``limit`` works."""

    institution_id: str
    from_year: int = Field(ge=1900, le=2100)
    to_year: int = Field(ge=1900, le=2100)
    limit: int = Field(ge=1, le=MAX_RECORDS)

    @field_validator("institution_id")
    @classmethod
    def _canonical_institution_id(cls, value: str) -> str:
        normalized = normalize_openalex_id(value, "I")
        if normalized is None:
            raise ValueError("not an OpenAlex institution ID such as I91712215")
        return normalized

    @model_validator(mode="after")
    def _check_period(self) -> Self:
        if self.to_year < self.from_year:
            raise ValueError("to_year must not be before from_year")
        if self.to_year - self.from_year >= MAX_YEAR_SPAN:
            raise ValueError(f"the period may span at most {MAX_YEAR_SPAN} years")
        return self


class IngestionReport(CanonicalModel):
    """The finished run and the quality of what it processed.

    ``run`` holds the counters of this run. ``quality`` summarises the
    records this run stored (plus the number it rejected); it does not
    describe the whole database.
    """

    institution: Institution
    run: IngestionRun
    quality: QualityReport


def describe(exc: BaseException) -> str:
    """A short description of a failure that is safe to store and show.

    Never the exception's own text for HTTP errors: request URLs contain the
    OpenAlex API key.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.HTTPError):
        return type(exc).__name__
    if isinstance(exc, ValidationError):
        return "unexpected response structure"
    return str(exc) or type(exc).__name__


@dataclass
class _Progress:
    """What happened since progress was last written to the run."""

    counters: dict[str, int] = field(default_factory=dict)
    crossref: dict[str, int] = field(default_factory=dict)
    statuses: dict[str, int] = field(default_factory=dict)
    needs_review: int = 0
    duplicate_ids: list[str] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    source_failures: list[SourceFailure] = field(default_factory=list)

    def count(self, name: str, amount: int = 1) -> None:
        self.counters[name] = self.counters.get(name, 0) + amount


class IngestionService:
    def __init__(
        self,
        *,
        openalex: OpenAlexClient,
        crossref: CrossrefClient,
        institutions: InstitutionRepository,
        publications: PublicationRepository,
        runs: IngestionRunRepository,
        crossref_delay: float = 0.0,
        stale_after: timedelta = timedelta(minutes=15),
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._openalex = openalex
        self._crossref = crossref
        self._institutions = institutions
        self._publications = publications
        self._runs = runs
        self._crossref_delay = crossref_delay
        self._stale_after = stale_after
        self._sleep = sleep
        self._now = now

    # --- institutions -----------------------------------------------------

    def search_institutions(self, query: str) -> tuple[Institution, ...]:
        """Institutions OpenAlex finds for a name, best match first."""
        try:
            response = self._openalex.search_institutions(query)
        except SOURCE_ERRORS as exc:
            raise SourceUnavailableError(f"OpenAlex: {describe(exc)}") from None
        results = response.get("results")
        found = []
        for raw in results if isinstance(results, list) else []:
            try:
                found.append(normalize_openalex_institution(raw))
            except NormalizationError:
                continue
        return tuple(found)

    def select_institution(self, query: str) -> Institution:
        """The one institution a name refers to; never a silent best guess."""
        candidates = self.search_institutions(query)
        if not candidates:
            raise InstitutionNotFoundError(f"no institution matches {query!r}")
        exact = [
            item
            for item in candidates
            if item.name is not None and item.name.casefold() == query.casefold()
        ]
        if len(exact) == 1:
            return exact[0]
        if len(candidates) == 1:
            return candidates[0]
        raise AmbiguousInstitutionError(query, candidates)

    def resolve_institution(self, institution_id: str) -> Institution:
        """Look the institution up in OpenAlex by ID."""
        try:
            raw = self._openalex.get_institution(institution_id)
        except SOURCE_ERRORS as exc:
            raise SourceUnavailableError(f"OpenAlex: {describe(exc)}") from None
        if raw is None:
            raise InstitutionNotFoundError(
                f"OpenAlex has no institution {institution_id}"
            )
        try:
            institution = normalize_openalex_institution(raw)
        except NormalizationError as exc:
            raise SourceUnavailableError(f"OpenAlex: {exc}") from None
        if institution.openalex_id != institution_id:
            raise SourceUnavailableError("OpenAlex returned a different institution")
        return institution

    # --- ingestion --------------------------------------------------------

    def run(self, request: IngestionRequest) -> IngestionReport:
        """Ingest and return the report.

        Raises:
            IngestionError: The institution could not be resolved.
            PyMongoError: The database is unavailable, so not even the run
                could be recorded.
        """
        institution = self.resolve_institution(request.institution_id)
        self._runs.interrupt_stale(self._stale_after)
        self._institutions.upsert(institution)
        run = self._runs.create(
            institution.openalex_id,
            year=request.from_year,
            to_year=None if request.to_year == request.from_year else request.to_year,
            record_limit=request.limit,
        )

        results: list[ReconciliationResult] = []
        stored: dict[str, None] = {}
        seen: set[str] = set()
        totals = _Progress()
        stop: RetrievalStop = "exhausted"
        error: str | None = None
        available: int | None = None
        remaining = request.limit

        try:
            for page in self._pages(request):
                if isinstance(page, BaseException):
                    stop, error = "source_error", f"OpenAlex: {describe(page)}"
                    failure = SourceFailure(source="openalex", detail=describe(page))
                    self._runs.record_progress(
                        run.run_id, IngestionCounters(), source_failures=[failure]
                    )
                    logger.error(
                        "source_failure run_id=%s source=openalex error=%s",
                        run.run_id,
                        describe(page),
                    )
                    break
                available = page.meta.count
                batch = page.results[:remaining]
                remaining -= len(batch)
                progress, database_error = self._process_batch(
                    batch, request, run.run_id, seen, stored, results
                )
                self._flush(run.run_id, progress, totals)
                if database_error is not None:
                    stop, error = "database_error", database_error
                    break
                if remaining == 0:
                    retrieved = totals.counters.get("retrieved", 0)
                    more = page.meta.next_cursor is not None or len(batch) < len(
                        page.results
                    )
                    if more and retrieved < available:
                        stop = "limit_reached"
                    break
            return self._finish(
                run.run_id, institution, stop, error, available, totals, stored, results
            )
        except PyMongoError as exc:
            logger.error(
                "ingestion_run_not_finalised run_id=%s error=%s",
                run.run_id,
                type(exc).__name__,
            )
            raise

    def _pages(
        self, request: IngestionRequest
    ) -> Iterator[OpenAlexWorksPage | BaseException]:
        """Pages from OpenAlex; a retrieval failure is yielded as the last item."""
        pages = self._openalex.iter_pages(
            institution_id=request.institution_id,
            year=request.from_year,
            to_year=request.to_year,
            per_page=min(OPENALEX_PAGE_SIZE, request.limit),
        )
        while True:
            try:
                yield next(pages)
            except StopIteration:
                return
            except SOURCE_ERRORS as exc:
                yield exc
                return

    def _process_batch(
        self,
        batch: Sequence[object],
        request: IngestionRequest,
        run_id: str,
        seen: set[str],
        stored: dict[str, None],
        results: list[ReconciliationResult],
    ) -> tuple[_Progress, str | None]:
        """Normalise, enrich, reconcile and store one page of records."""
        progress = _Progress()
        progress.count("retrieved", len(batch))
        scope = IngestionScope(
            institution_id=request.institution_id,
            year=request.from_year,
            to_year=request.to_year,
        )

        # Pass 1: sort every retrieved record into invalid, repeated or usable.
        usable: list[tuple[Publication, object]] = []
        for raw in batch:
            try:
                publication = normalize_openalex(raw)
            except NormalizationError as exc:
                progress.count("invalid")
                identifier = raw.get("id") if isinstance(raw, dict) else None
                progress.rejections.append(
                    Rejection(
                        identifier=identifier if isinstance(identifier, str) else None,
                        reason=str(exc),
                    )
                )
                continue
            progress.count("normalized")
            if publication.openalex_id in seen:
                progress.count("duplicates")
                progress.duplicate_ids.append(publication.openalex_id)
                logger.warning(
                    "duplicate_input run_id=%s openalex_id=%s",
                    run_id,
                    publication.openalex_id,
                )
                continue
            seen.add(publication.openalex_id)
            usable.append((publication, raw))

        # Pass 2: enrich, reconcile and store the usable ones.
        for index, (publication, raw) in enumerate(usable):
            record = self._build_record(publication, raw, scope, progress)
            try:
                outcome = self._publications.upsert(
                    record, institution_id=request.institution_id, run_id=run_id
                )
            except PyMongoError as exc:
                progress.count("persistence_failures", len(usable) - index)
                logger.error(
                    "database_failure run_id=%s openalex_id=%s error=%s",
                    run_id,
                    publication.openalex_id,
                    type(exc).__name__,
                )
                return progress, (
                    f"{type(exc).__name__} while storing {publication.openalex_id}"
                )
            result = record.reconciliation
            assert result is not None
            stored[publication.openalex_id] = None
            results.append(result)
            progress.count("processed")
            progress.count(outcome.action)
            progress.crossref[result.crossref.status] = (
                progress.crossref.get(result.crossref.status, 0) + 1
            )
            progress.statuses[result.status] = (
                progress.statuses.get(result.status, 0) + 1
            )
            progress.needs_review += int(result.needs_review)
        return progress, None

    def _build_record(
        self,
        publication: Publication,
        raw: object,
        scope: IngestionScope,
        progress: _Progress,
    ) -> PublicationRecord:
        retrieved_at = self._now()
        sources = [
            SourceRecord.from_payload(
                "openalex",
                raw,
                record_id=publication.openalex_id,
                retrieved_at=retrieved_at,
            )
        ]
        metadata: CrossrefMetadata | None = None
        if publication.doi is None:
            retrieval = SourceRetrieval(source="crossref", status="not_attempted")
        else:
            retrieval, metadata, crossref_raw = self._lookup_crossref(publication.doi)
            if crossref_raw is not None:
                sources.append(
                    SourceRecord.from_payload(
                        "crossref",
                        crossref_raw,
                        record_id=publication.doi,
                        retrieved_at=self._now(),
                    )
                )
            if retrieval.status == "error":
                progress.source_failures.append(
                    SourceFailure(
                        source="crossref",
                        identifier=publication.doi,
                        detail=retrieval.detail,
                    )
                )
        result = reconcile_publication(publication, retrieval, metadata, scope=scope)
        return PublicationRecord(
            publication=publication, reconciliation=result, sources=tuple(sources)
        )

    def _lookup_crossref(
        self, doi: str
    ) -> tuple[SourceRetrieval, CrossrefMetadata | None, dict[str, object] | None]:
        def outcome(status: str, detail: str | None = None) -> SourceRetrieval:
            return SourceRetrieval.model_validate(
                {"source": "crossref", "status": status, "detail": detail}
            )

        try:
            raw = self._crossref.get_work(doi)
        except SOURCE_ERRORS as exc:
            logger.warning(
                "source_failure source=crossref doi=%s error=%s", doi, describe(exc)
            )
            return outcome("error", describe(exc)), None, None
        finally:
            if self._crossref_delay:
                self._sleep(self._crossref_delay)
        if raw is None:
            return outcome("not_found"), None, None
        try:
            return outcome("retrieved"), normalize_crossref(raw), raw
        except NormalizationError as exc:
            return outcome("error", f"unusable Crossref record: {exc}"), None, None

    def _flush(self, run_id: str, progress: _Progress, totals: _Progress) -> None:
        """Write one batch's progress to the run and add it to the totals."""
        self._runs.record_progress(
            run_id,
            IngestionCounters(**progress.counters),
            duplicate_ids=progress.duplicate_ids,
            source_failures=progress.source_failures,
            crossref=CrossrefOutcomes(**progress.crossref),
            reconciliation=ClassificationCounts(**progress.statuses),
            needs_review=progress.needs_review,
            rejections=progress.rejections,
        )
        for name, amount in progress.counters.items():
            totals.count(name, amount)
        for name, amount in progress.crossref.items():
            totals.crossref[name] = totals.crossref.get(name, 0) + amount

    def _finish(
        self,
        run_id: str,
        institution: Institution,
        stop: RetrievalStop,
        error: str | None,
        available: int | None,
        totals: _Progress,
        stored: dict[str, None],
        results: Sequence[ReconciliationResult],
    ) -> IngestionReport:
        conflicts = self._publications.identity_conflicts(list(stored))
        involved = {conflict.openalex_id for conflict in conflicts}
        if conflicts:
            self._runs.record_progress(
                run_id,
                IngestionCounters(identity_conflicts=len(involved)),
                identity_conflicts=conflicts,
            )
        self._runs.record_retrieval(run_id, available=available, stop=stop)

        lookup_errors = totals.crossref.get("error", 0)
        if error is None and lookup_errors:
            error = f"{lookup_errors} Crossref lookup(s) failed"
        if error is None:
            run = self._runs.mark_completed(run_id)
        elif stored:
            run = self._runs.mark_partially_completed(run_id, error)
        else:
            run = self._runs.mark_failed(run_id, error)
        return IngestionReport(
            institution=institution,
            run=run,
            quality=build_quality_report(
                results, records_rejected=totals.counters.get("invalid", 0)
            ),
        )


def build_ingestion_service(
    config: Settings,
    *,
    openalex_http: httpx.Client,
    crossref_http: httpx.Client,
    database: Database[Document],
) -> IngestionService:
    """Assemble the service from configuration and shared connections."""
    api_key = config.openalex_api_key
    return IngestionService(
        openalex=OpenAlexClient(
            client=openalex_http,
            api_key=api_key.get_secret_value() if api_key else "",
        ),
        crossref=CrossrefClient(client=crossref_http, email=config.crossref_email),
        institutions=InstitutionRepository(database),
        publications=PublicationRepository(database),
        runs=IngestionRunRepository(database),
        crossref_delay=config.crossref_request_delay,
        stale_after=timedelta(minutes=config.ingestion_stale_after_minutes),
    )
