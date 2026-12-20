"""Storage of ingestion runs: what was requested and what happened."""

import logging
import uuid
from collections.abc import Sequence

from pymongo import ReturnDocument
from pymongo.database import Database

from researchlens_backend.db.indexes import INGESTION_RUNS
from researchlens_backend.db.mongodb import Document
from researchlens_backend.repositories._documents import Clock, dump, load, utc_now
from researchlens_backend.repositories.models import (
    IdentityConflict,
    IngestionCounters,
    IngestionRun,
    RunStatus,
    SourceFailure,
)

logger = logging.getLogger(__name__)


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
        record_limit: int | None = None,
    ) -> IngestionRun:
        """Record that a run started and return it with its new ID."""
        document: Document = {
            "_id": uuid.uuid4().hex,
            "institution_id": institution_id,
            "year": year,
            "record_limit": record_limit,
            "status": "running",
            "started_at": self._now(),
            "completed_at": None,
            "counters": dump(IngestionCounters()),
            "duplicate_ids": [],
            "identity_conflicts": [],
            "source_failures": [],
            "error": None,
        }
        self._collection.insert_one(document)
        logger.info(
            "ingestion_run_started run_id=%s institution_id=%s year=%s limit=%s",
            document["_id"],
            institution_id,
            year,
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
    ) -> IngestionRun:
        """Add ``progress`` to the run's counters and append the details.

        Counters are incremented atomically in the database, so progress can
        be reported in several steps without reading the run first.
        """
        increments = {
            f"counters.{name}": value for name, value in dump(progress).items() if value
        }
        appended = {
            "duplicate_ids": list(duplicate_ids),
            "identity_conflicts": [dump(item) for item in identity_conflicts],
            "source_failures": [dump(item) for item in source_failures],
        }
        update: Document = {
            "$push": {
                name: {"$each": items} for name, items in appended.items() if items
            }
        }
        if increments:
            update["$inc"] = increments
        if not update["$push"]:
            del update["$push"]
        if not update:
            return self._require(run_id)
        return self._update_running(run_id, update)

    def mark_completed(self, run_id: str) -> IngestionRun:
        return self._finish(run_id, "completed", None)

    def mark_partially_completed(self, run_id: str, error: str) -> IngestionRun:
        """Some records were stored before the run had to stop."""
        return self._finish(run_id, "partially_completed", error)

    def mark_failed(self, run_id: str, error: str) -> IngestionRun:
        return self._finish(run_id, "failed", error)

    def get(self, run_id: str) -> IngestionRun | None:
        document = self._collection.find_one({"_id": run_id})
        return None if document is None else _from_document(document)

    def list_runs(
        self, *, institution_id: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[IngestionRun, ...]:
        """Historical runs, newest first."""
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        query = {} if institution_id is None else {"institution_id": institution_id}
        cursor = (
            self._collection.find(query)
            .sort([("started_at", -1), ("_id", 1)])
            .skip(offset)
            .limit(limit)
        )
        return tuple(_from_document(document) for document in cursor)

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


def _from_document(document: Document) -> IngestionRun:
    return IngestionRun(
        run_id=document["_id"],
        institution_id=document["institution_id"],
        year=document["year"],
        record_limit=document["record_limit"],
        status=document["status"],
        started_at=document["started_at"],
        completed_at=document["completed_at"],
        counters=load(IngestionCounters, document["counters"]),
        duplicate_ids=tuple(document["duplicate_ids"]),
        identity_conflicts=tuple(
            load(IdentityConflict, item) for item in document["identity_conflicts"]
        ),
        source_failures=tuple(
            load(SourceFailure, item) for item in document["source_failures"]
        ),
        error=document["error"],
    )
