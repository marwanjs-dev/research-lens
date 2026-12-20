"""Storage of publications with their evidence and reconciliation results.

Identity: one document per OpenAlex work ID (stored as ``_id``). Which
institutions a publication belongs to is a separate, growing set on that one
document, so a paper shared by two institutions is still one publication.
"""

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from datetime import datetime

from pymongo import ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from researchlens_backend.db.indexes import PUBLICATIONS
from researchlens_backend.db.mongodb import Document
from researchlens_backend.models import ExternalEvidence, Publication
from researchlens_backend.reconciliation.models import ReconciliationResult
from researchlens_backend.repositories._documents import Clock, dump, load, utc_now
from researchlens_backend.repositories.models import (
    IdentityConflict,
    PublicationEvidence,
    PublicationFilter,
    PublicationRecord,
    PublicationVersion,
    SourceRecord,
    StoredPublication,
    UpsertAction,
    UpsertOutcome,
)
from researchlens_backend.validation.identifiers import normalize_doi

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 50
MAX_PAGE_SIZE = 200

# Listing and lookups leave the large evidence fields in the database.
_WITHOUT_EVIDENCE = {
    "sources": 0,
    "original_sources": 0,
    "external_evidence": 0,
    "history": 0,
    "reconciliation.fields": 0,
    "reconciliation.crossref_metadata": 0,
}


class PublicationRepository:
    def __init__(self, database: Database[Document], now: Clock = utc_now) -> None:
        self._collection = database[PUBLICATIONS]
        self._now = now

    def upsert(
        self,
        record: PublicationRecord,
        *,
        institution_id: str,
        run_id: str | None = None,
    ) -> UpsertOutcome:
        """Store the record and associate it with ``institution_id``.

        Safe to repeat: the same record stored twice leaves one document, and
        the second call reports "unchanged". Each step is a single atomic
        MongoDB operation; nothing is read first and written afterwards.
        """
        publication = record.publication
        openalex_id = publication.openalex_id
        now = self._now()
        content_hash = _content_hash(record)

        # Step 1: if exactly this content is already stored, only note that it
        # was seen again and make sure the institution is associated.
        previous = self._collection.find_one_and_update(
            {"_id": openalex_id, "content_hash": content_hash},
            {
                "$set": {"last_seen_at": now, "last_run_id": run_id},
                "$addToSet": {"institution_ids": institution_id},
            },
            projection={"institution_ids": 1},
            return_document=ReturnDocument.BEFORE,
        )
        conflicts: list[IdentityConflict] = []
        action: UpsertAction
        if previous is not None:
            known = institution_id in previous["institution_ids"]
            action = "unchanged" if known else "updated"
        else:
            # Step 2: new or changed content. One atomic upsert.
            previous = self._write(record, institution_id, run_id, now, content_hash)
            action = "inserted" if previous is None else "updated"
            conflicts = self._flag_conflicts(publication, previous)

        logger.info(
            "publication_stored openalex_id=%s action=%s institution_id=%s run_id=%s",
            openalex_id,
            action,
            institution_id,
            run_id,
        )
        return UpsertOutcome(
            openalex_id=openalex_id, action=action, conflicts=tuple(conflicts)
        )

    def get(self, openalex_id: str) -> StoredPublication | None:
        document = self._collection.find_one({"_id": openalex_id}, _WITHOUT_EVIDENCE)
        return None if document is None else _to_stored(document)

    def find_by_doi(self, doi: str) -> tuple[StoredPublication, ...]:
        """Publications carrying this DOI, given in any common notation.

        Normally zero or one. More than one means an identity conflict: the
        records are stored separately and flagged, never merged.
        """
        normalized = normalize_doi(doi)
        if normalized is None:
            return ()
        cursor = self._collection.find(
            {"publication.doi": normalized}, _WITHOUT_EVIDENCE
        ).sort("_id", 1)
        return tuple(_to_stored(document) for document in cursor)

    def list_publications(
        self,
        filters: PublicationFilter | None = None,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[StoredPublication, ...]:
        """One page of publications in a stable order (by OpenAlex ID)."""
        if not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
        if offset < 0:
            raise ValueError("offset must not be negative")
        cursor = (
            self._collection.find(build_query(filters), _WITHOUT_EVIDENCE)
            .sort("_id", 1)
            .skip(offset)
            .limit(limit)
        )
        return tuple(_to_stored(document) for document in cursor)

    def count(self, filters: PublicationFilter | None = None) -> int:
        """How many publications ``list_publications`` would return over all pages."""
        return self._collection.count_documents(build_query(filters))

    def get_evidence(self, openalex_id: str) -> PublicationEvidence | None:
        """Source payloads, reconciliation result and change history."""
        document = self._collection.find_one({"_id": openalex_id})
        if document is None:
            return None
        reconciliation = None
        if document["reconciliation"] is not None:
            reconciliation = load(
                ReconciliationResult,
                {**document["reconciliation"], "publication": document["publication"]},
            )
        return PublicationEvidence(
            openalex_id=openalex_id,
            reconciliation=reconciliation,
            sources=_to_sources(document["sources"]),
            original_sources=_to_sources(document["original_sources"]),
            external_evidence=tuple(
                load(ExternalEvidence, item) for item in document["external_evidence"]
            ),
            history=tuple(
                PublicationVersion(**version) for version in document["history"]
            ),
        )

    def identity_conflicts(
        self, openalex_ids: Sequence[str]
    ) -> tuple[IdentityConflict, ...]:
        """Every recorded identity conflict of the given publications."""
        cursor = self._collection.find(
            {
                "_id": {"$in": list(openalex_ids)},
                "identity_conflicts.0": {"$exists": 1},
            },
            {"identity_conflicts": 1},
        ).sort("_id", 1)
        return tuple(
            load(IdentityConflict, item)
            for document in cursor
            for item in document["identity_conflicts"]
        )

    def _write(
        self,
        record: PublicationRecord,
        institution_id: str,
        run_id: str | None,
        now: datetime,
        content_hash: str,
    ) -> Document | None:
        """Upsert the full document; returns what was stored before, if any."""
        publication = record.publication
        result = record.reconciliation
        sources = [_source_document(item) for item in record.sources]
        version = PublicationVersion(
            recorded_at=now,
            run_id=run_id,
            content_hash=content_hash,
            doi=publication.doi,
            citation_count=publication.citation_count,
            reconciliation_status=None if result is None else result.status,
        )
        update: Document = {
            "$set": {
                "publication": dump(publication),
                "reconciliation": (
                    None if result is None else dump(result, exclude={"publication"})
                ),
                "sources": sources,
                "external_evidence": [dump(item) for item in record.external_evidence],
                "content_hash": content_hash,
                "updated_at": now,
                "last_seen_at": now,
                "last_run_id": run_id,
            },
            # Written once, when the publication is first stored, and never
            # touched by later updates: the original evidence stays traceable.
            "$setOnInsert": {
                "created_at": now,
                "first_run_id": run_id,
                "original_sources": sources,
            },
            # A set that only grows: an update for one institution can never
            # remove the association with another.
            "$addToSet": {"institution_ids": institution_id},
            "$push": {
                "history": {
                    "$each": [version.model_dump()],
                    "$slice": -HISTORY_LIMIT,
                }
            },
        }
        for attempt in (1, 2):
            try:
                return self._collection.find_one_and_update(
                    {"_id": publication.openalex_id},
                    update,
                    upsert=True,
                    projection={"publication.doi": 1},
                    return_document=ReturnDocument.BEFORE,
                )
            except DuplicateKeyError:
                # Two writers tried to insert the same new publication at the
                # same moment. The unique _id let exactly one win; the
                # document now exists, so repeating the upsert updates it.
                if attempt == 2:
                    raise
                logger.info(
                    "publication_upsert_retry openalex_id=%s", publication.openalex_id
                )
        raise AssertionError("unreachable")  # pragma: no cover

    def _flag_conflicts(
        self, publication: Publication, previous: Document | None
    ) -> list[IdentityConflict]:
        """Record identifier disagreements on every publication involved.

        Runs after the write, so of two concurrent writers at least the later
        one sees the other's document.
        """
        doi = publication.doi
        if doi is None:
            return []
        openalex_id = publication.openalex_id
        found: list[IdentityConflict] = []

        previous_doi = None if previous is None else previous["publication"]["doi"]
        if previous_doi is not None and previous_doi != doi:
            found.append(
                IdentityConflict(
                    kind="doi_changed",
                    openalex_id=openalex_id,
                    doi=doi,
                    previous_doi=previous_doi,
                )
            )

        others = self._collection.find(
            {"publication.doi": doi, "_id": {"$ne": openalex_id}}, {"_id": 1}
        ).sort("_id", 1)
        for other in others:
            found.append(
                IdentityConflict(
                    kind="shared_doi",
                    openalex_id=openalex_id,
                    doi=doi,
                    other_openalex_id=other["_id"],
                )
            )
            mirrored = IdentityConflict(
                kind="shared_doi",
                openalex_id=other["_id"],
                doi=doi,
                other_openalex_id=openalex_id,
            )
            self._collection.update_one(
                {"_id": other["_id"]},
                {"$addToSet": {"identity_conflicts": dump(mirrored)}},
            )

        if found:
            self._collection.update_one(
                {"_id": openalex_id},
                {
                    "$addToSet": {
                        "identity_conflicts": {"$each": [dump(item) for item in found]}
                    }
                },
            )
        for conflict in found:
            logger.warning(
                "identity_conflict kind=%s openalex_id=%s doi=%s "
                "other_openalex_id=%s previous_doi=%s",
                conflict.kind,
                conflict.openalex_id,
                conflict.doi,
                conflict.other_openalex_id,
                conflict.previous_doi,
            )
        return found


def build_query(filters: PublicationFilter | None) -> Document:
    query: Document = {}
    if filters is None:
        return query
    if filters.institution_id is not None:
        query["institution_ids"] = filters.institution_id
    years: Document = {}
    if filters.year is not None:
        years["$eq"] = filters.year
    if filters.from_year is not None:
        years["$gte"] = filters.from_year
    if filters.to_year is not None:
        years["$lte"] = filters.to_year
    if years:
        query["publication.publication_year"] = years
    if filters.needs_review is not None:
        query["reconciliation.needs_review"] = (
            True if filters.needs_review else {"$ne": True}
        )
    if filters.has_identity_conflict is not None:
        query["identity_conflicts.0"] = {"$exists": filters.has_identity_conflict}
    if filters.search:
        doi = normalize_doi(filters.search)
        if doi is not None:
            query["publication.doi"] = doi
        else:
            query["publication.title"] = {
                "$regex": re.escape(filters.search.strip()),
                "$options": "i",
            }
    if filters.status is not None:
        query["reconciliation.status"] = filters.status
    return query


def _content_hash(record: PublicationRecord) -> str:
    """Fingerprint of everything stored for a record except timestamps."""
    result = record.reconciliation
    content = {
        "publication": dump(record.publication),
        "reconciliation": (
            None if result is None else dump(result, exclude={"publication"})
        ),
        "sources": sorted((item.source, item.sha256) for item in record.sources),
        "external_evidence": [dump(item) for item in record.external_evidence],
    }
    text = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _source_document(record: SourceRecord) -> Document:
    return {
        "source": record.source,
        "record_id": record.record_id,
        "retrieved_at": record.retrieved_at,
        "sha256": record.sha256,
        "raw": record.raw,
    }


def _to_sources(documents: Sequence[Document]) -> tuple[SourceRecord, ...]:
    return tuple(
        SourceRecord(
            source=item["source"],
            record_id=item["record_id"],
            retrieved_at=item["retrieved_at"],
            raw=item["raw"],
        )
        for item in documents
    )


def _to_stored(document: Document) -> StoredPublication:
    reconciliation = document["reconciliation"]
    status = None if reconciliation is None else reconciliation["status"]
    return StoredPublication(
        publication=load(Publication, document["publication"]),
        institution_ids=tuple(document["institution_ids"]),
        reconciliation_status=status,
        needs_review=reconciliation is not None and reconciliation["needs_review"],
        identity_conflicts=tuple(
            load(IdentityConflict, item)
            for item in document.get("identity_conflicts", [])
        ),
        created_at=document["created_at"],
        updated_at=document["updated_at"],
        last_seen_at=document["last_seen_at"],
        first_run_id=document["first_run_id"],
        last_run_id=document["last_run_id"],
    )
