"""Storage of the institutions ResearchLens tracks."""

from pymongo import ReturnDocument
from pymongo.database import Database

from researchlens_backend.db.indexes import INSTITUTIONS
from researchlens_backend.db.mongodb import Document
from researchlens_backend.models import Institution
from researchlens_backend.repositories._documents import Clock, utc_now
from researchlens_backend.repositories.models import StoredInstitution

_FIELDS = ("name", "ror", "country_code")


class InstitutionRepository:
    def __init__(self, database: Database[Document], now: Clock = utc_now) -> None:
        self._collection = database[INSTITUTIONS]
        self._now = now

    def upsert(self, institution: Institution) -> StoredInstitution:
        """Create the institution or update what is known about it.

        Only known values are written, so a sparse record (an ID without a
        name, as found in some author affiliations) never erases a name, ROR
        or country that an earlier record supplied.
        """
        now = self._now()
        known = {
            name: getattr(institution, name)
            for name in _FIELDS
            if getattr(institution, name) is not None
        }
        document = self._collection.find_one_and_update(
            {"_id": institution.openalex_id},
            {"$set": {**known, "updated_at": now}, "$setOnInsert": {"created_at": now}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        assert document is not None  # an upsert always leaves a document
        return _from_document(document)

    def get(self, openalex_id: str) -> StoredInstitution | None:
        document = self._collection.find_one({"_id": openalex_id})
        return None if document is None else _from_document(document)

    def count(self) -> int:
        """How many institutions ``list_institutions`` returns over all pages."""
        return self._collection.count_documents({})

    def list_institutions(
        self, *, limit: int = 100, offset: int = 0
    ) -> tuple[StoredInstitution, ...]:
        """Institutions ordered by OpenAlex ID."""
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset non-negative")
        cursor = self._collection.find().sort("_id", 1).skip(offset).limit(limit)
        return tuple(_from_document(document) for document in cursor)


def _from_document(document: Document) -> StoredInstitution:
    return StoredInstitution(
        institution=Institution(
            openalex_id=document["_id"],
            **{name: document.get(name) for name in _FIELDS},
        ),
        created_at=document["created_at"],
        updated_at=document["updated_at"],
    )
