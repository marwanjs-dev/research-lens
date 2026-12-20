"""Collection names and index definitions.

Every index exists for a query the repositories actually run; see
docs/milestone-mongodb-persistence.md for the reasoning behind each one.
"""

from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.database import Database

from researchlens_backend.db.mongodb import Document

INSTITUTIONS = "institutions"
PUBLICATIONS = "publications"
INGESTION_RUNS = "ingestion_runs"

# The OpenAlex ID is stored as ``_id`` in institutions and publications and
# the run ID as ``_id`` in ingestion_runs, so MongoDB's built-in unique
# ``_id`` index enforces all three identities without an extra index.
PUBLICATION_INDEXES = (
    # DOI lookup. Deliberately NOT unique: OpenAlex can hold two work IDs for
    # one DOI and both must be stored and flagged, not rejected or merged.
    # Partial, so publications without a DOI take no space in it. The filter
    # is written as "greater than the empty string" (true for every DOI and
    # for no null) because the query planner can prove that a DOI equality
    # query satisfies it; with {"$type": "string"} it cannot, and DOI lookups
    # silently fall back to scanning the whole collection.
    IndexModel(
        [("publication.doi", ASCENDING)],
        name="doi_lookup",
        partialFilterExpression={"publication.doi": {"$gt": ""}},
    ),
    # "Publications of institution X" and "... of institution X in year Y".
    IndexModel(
        [("institution_ids", ASCENDING), ("publication.publication_year", ASCENDING)],
        name="institution_year",
    ),
    # Year across all institutions.
    IndexModel([("publication.publication_year", ASCENDING)], name="year"),
    # "Show me every conflict" / "everything that matched".
    IndexModel([("reconciliation.status", ASCENDING)], name="reconciliation_status"),
)

INGESTION_RUN_INDEXES = (
    # Run history of one institution, newest first.
    IndexModel(
        [("institution_id", ASCENDING), ("started_at", DESCENDING)],
        name="institution_history",
    ),
)


def ensure_indexes(database: Database[Document]) -> None:
    """Create the indexes if they do not exist yet. Safe to call repeatedly."""
    database[PUBLICATIONS].create_indexes(list(PUBLICATION_INDEXES))
    database[INGESTION_RUNS].create_indexes(list(INGESTION_RUN_INDEXES))
