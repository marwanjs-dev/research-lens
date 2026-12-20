"""Storage of ingestion runs: what was requested and what happened."""

import logging
import uuid
from collections.abc import Sequence
from datetime import timedelta

from pymongo import ReturnDocument
from pymongo.database import Database

from researchlens_backend.db.indexes import INGESTION_RUNS
from researchlens_backend.db.mongodb import Document
from researchlens_backend.reconciliation.models import ClassificationCounts
from researchlens_backend.repositories._documents import Clock, dump, load, utc_now
from researchlens_backend.repositories.models import (
    CrossrefOutcomes,
    IdentityConflict,
    IngestionCounters,
    IngestionRun,
    Rejection,
    RetrievalStop,
    RunStatus,
    SourceFailure,
)

logger = logging.getLogger(__name__)

MAX_STORED_REJECTIONS = 200


class RunStateError(Exception):
    """The run does not exist or is no longer running."""


class IngestionRunRepository:
    def __init__(self, database: Database[Document], now: Clock = utc_now) -> None:
        self._collection = database[INGESTION_RUNS]
        self._now = now

    def create(
        self,
        institution_id: str,
        *,
        year: int | None = None,
        to_year: int | None = None,
        record_limit: int | None = None,
    ) -> IngestionRun:
        """Record that a run started and return it with its new ID."""
        now = self._now()
        document: Document = {
            "_id": uuid.uuid4().hex,
            "institution_id": institution_id,
            "year": year,
            "to_year": to_year,
            "record_limit": record_limit,
            "status": "running",
            "started_at": now,
            "heartbeat_at": now,
            "completed_at": None,
            "available": None,
            "retrieval_stop": None,
            "counters": dump(IngestionCounters()),
            "crossref_outcomes": dump(CrossrefOutcomes()),
            "reconciliation_outcomes": dump(ClassificationCounts()),
            "needs_review": 0,
            "rejections": [],
            "duplicate_ids": [],
            "identity_conflicts": [],
            "source_failures": [],
            "error": None,
        }
        self._collection.insert_one(document)
        logger.info(
            "ingestion_run_started run_id=%s institution_id=%s year=%s to_year=%s "
            "limit=%s",
            document["_id"],
            institution_id,
            year,
            to_year,
            record_limit,
        )
        return _from_document(document)

    def record_progress(
        self,
        run_id: str,
        progress: IngestionCounters,
        *,
        duplicate_ids: Sequence[str] = (),
        identity_conflicts: Sequence[IdentityConflict] = (),
        source_failures: Sequence[SourceFailure] = (),
        crossref: CrossrefOutcomes | None = None,
        reconciliation: ClassificationCounts | None = None,
        needs_review: int = 0,
        rejections: Sequence[Rejection] = (),
    ) -> IngestionRun:
        """Add ``progress`` to the run's counters and append the details.

        Counters are incremented atomically in the database, so progress can
        be reported in several steps without reading the run first. Any
        progress also refreshes the run's heartbeat.
        """
        groups = {
            "counters": dump(progress),
            "crossref_outcomes": {} if crossref is None else dump(crossref),
            "reconciliation_outcomes": (
                {} if reconciliation is None else dump(reconciliation)
            ),
        }
        increments = {
            f"{group}.{name}": value
            for group, values in groups.items()
            for name, value in values.items()
            if value
        }
        if needs_review:
            increments["needs_review"] = needs_review
        pushes: Document = {
            name: {"$each": items}
            for name, items in {
                "duplicate_ids": list(duplicate_ids),
                "identity_conflicts": [dump(item) for item in identity_conflicts],
                "source_failures": [dump(item) for item in source_failures],
            }.items()
            if items
        }
        if rejections:
            # Keep the first rejections; the counter still counts all of them.
            pushes["rejections"] = {
                "$each": [dump(item) for item in rejections],
                "$slice": MAX_STORED_REJECTIONS,
            }
        if not increments and not pushes:
            return self._require(run_id)
        update: Document = {"$set": {"heartbeat_at": self._now()}}
        if increments:
            update["$inc"] = increments
        if pushes:
            update["$push"] = pushes
        return self._update_running(run_id, update)

    def record_retrieval(
        self, run_id: str, *, available: int | None, stop: RetrievalStop
    ) -> IngestionRun:
        """Note how many records the source offered and why retrieval ended."""
        return self._update_running(
            run_id, {"$set": {"available": available, "retrieval_stop": stop}}
        )

    def mark_completed(self, run_id: str) -> IngestionRun:
        return self._finish(run_id, "completed", None)

    def mark_partially_completed(self, run_id: str, error: str) -> IngestionRun:
        """Something was stored, but not everything that was asked for."""
        return self._finish(run_id, "partially_completed", error)

    def mark_failed(self, run_id: str, error: str) -> IngestionRun:
        return self._finish(run_id, "failed", error)

    def interrupt_stale(self, older_than: timedelta) -> int:
        """Close runs that stopped reporting progress as "interrupted".

        A run is created as "running" and only its own process can finish it.
        If that process dies, nothing would ever change the status. A run
        whose last heartbeat is older than ``older_than`` is therefore closed
        as "interrupted". What it stored stays stored, and repeating the
        ingestion is safe. Returns the number of runs closed.
        """
        now = self._now()
        result = self._collection.update_many(
            {"status": "running", "heartbeat_at": {"$lt": now - older_than}},
            {
                "$set": {
                    "status": "interrupted",
                    "completed_at": now,
                    "error": "No progress was recorded; the process probably stopped.",
                }
            },
        )
        if result.modified_count:
            logger.warning("ingestion_runs_interrupted count=%d", result.modified_count)
        return result.modified_count

    def get(self, run_id: str) -> IngestionRun | None:
        document = self._collection.find_one({"_id": run_id})
        return None if document is None else _from_document(document)

    def list_runs(
        self, *, institution_id: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[IngestionRun, ...]:
        """Historical runs, newest first."""
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        cursor = (
            self._collection.find(_query(institution_id))
            .sort([("started_at", -1), ("_id", 1)])
            .skip(offset)
            .limit(limit)
        )
        return tuple(_from_document(document) for document in cursor)

    def count(self, *, institution_id: str | None = None) -> int:
        """How many runs ``list_runs`` would return over all pages."""
        return self._collection.count_documents(_query(institution_id))

    def _finish(
        self, run_id: str, status: RunStatus, error: str | None
    ) -> IngestionRun:
        run = self._update_running(
            run_id,
            {"$set": {"status": status, "completed_at": self._now(), "error": error}},
        )
        logger.info(
            "ingestion_run_finished run_id=%s status=%s retrieved=%d processed=%d "
            "inserted=%d updated=%d unchanged=%d duplicates=%d invalid=%d "
            "identity_conflicts=%d",
            run_id,
            status,
            run.counters.retrieved,
            run.counters.processed,
            run.counters.inserted,
            run.counters.updated,
            run.counters.unchanged,
            run.counters.duplicates,
            run.counters.invalid,
            run.counters.identity_conflicts,
        )
        return run

    def _update_running(self, run_id: str, update: Document) -> IngestionRun:
        # The status is part of the filter, so a finished run can never be
        # changed again, even by two callers acting at the same moment.
        document = self._collection.find_one_and_update(
            {"_id": run_id, "status": "running"},
            update,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise RunStateError(f"run {run_id} does not exist or already finished")
        return _from_document(document)

    def _require(self, run_id: str) -> IngestionRun:
        run = self.get(run_id)
        if run is None or run.status != "running":
            raise RunStateError(f"run {run_id} does not exist or already finished")
        return run


def _query(institution_id: str | None) -> Document:
    return {} if institution_id is None else {"institution_id": institution_id}


def _from_document(document: Document) -> IngestionRun:
    return IngestionRun(
        run_id=document["_id"],
        institution_id=document["institution_id"],
        year=document["year"],
        to_year=document.get("to_year"),
        record_limit=document["record_limit"],
        status=document["status"],
        started_at=document["started_at"],
        heartbeat_at=document.get("heartbeat_at"),
        completed_at=document["completed_at"],
        available=document.get("available"),
        retrieval_stop=document.get("retrieval_stop"),
        counters=load(IngestionCounters, document["counters"]),
        crossref_outcomes=load(CrossrefOutcomes, document.get("crossref_outcomes", {})),
        reconciliation_outcomes=load(
            ClassificationCounts, document.get("reconciliation_outcomes", {})
        ),
        needs_review=document.get("needs_review", 0),
        rejections=tuple(
            load(Rejection, item) for item in document.get("rejections", [])
        ),
        duplicate_ids=tuple(document["duplicate_ids"]),
        identity_conflicts=tuple(
            load(IdentityConflict, item) for item in document["identity_conflicts"]
        ),
        source_failures=tuple(
            load(SourceFailure, item) for item in document["source_failures"]
        ),
        error=document["error"],
    )
