"""InstitutionRepository against a real MongoDB."""

from datetime import UTC, datetime

import pytest
from pymongo.database import Database

from researchlens_backend.db.mongodb import Document
from researchlens_backend.models import Institution
from researchlens_backend.repositories import InstitutionRepository

pytestmark = pytest.mark.mongodb

SAARLAND = Institution(
    openalex_id="I91712215",
    name="Universität des Saarlandes",
    ror="01jdpyv68",
    country_code="DE",
)


def test_insert_and_retrieve(institutions: InstitutionRepository) -> None:
    stored = institutions.upsert(SAARLAND)

    assert stored.institution == SAARLAND
    assert stored.created_at == stored.updated_at == datetime(2026, 1, 1, tzinfo=UTC)
    assert institutions.get("I91712215") == stored


def test_unknown_institution(institutions: InstitutionRepository) -> None:
    assert institutions.get("I404") is None
    assert institutions.list_institutions() == ()


def test_upserting_twice_keeps_one_institution(
    institutions: InstitutionRepository, database: Database[Document]
) -> None:
    first = institutions.upsert(SAARLAND)
    second = institutions.upsert(SAARLAND.model_copy(update={"name": "Saarland Uni"}))

    assert database["institutions"].count_documents({}) == 1
    assert second.institution.name == "Saarland Uni"
    assert second.created_at == first.created_at
    assert second.updated_at > first.updated_at


def test_sparse_record_does_not_erase_known_values(
    institutions: InstitutionRepository,
) -> None:
    institutions.upsert(SAARLAND)

    stored = institutions.upsert(Institution(openalex_id="I91712215"))

    assert stored.institution == SAARLAND


def test_institution_known_only_by_id(institutions: InstitutionRepository) -> None:
    stored = institutions.upsert(Institution(openalex_id="I7"))

    assert stored.institution == Institution(openalex_id="I7")


def test_list_is_ordered_and_paginated(institutions: InstitutionRepository) -> None:
    for openalex_id in ("I3", "I1", "I2"):
        institutions.upsert(Institution(openalex_id=openalex_id))

    def ids(**page: int) -> list[str]:
        return [
            item.institution.openalex_id
            for item in institutions.list_institutions(**page)
        ]

    assert ids() == ["I1", "I2", "I3"]
    assert ids(limit=2) == ["I1", "I2"]
    assert ids(limit=2, offset=2) == ["I3"]
    assert ids(offset=3) == []


@pytest.mark.parametrize("page", [{"limit": 0}, {"offset": -1}])
def test_invalid_page_is_rejected(
    institutions: InstitutionRepository, page: dict[str, int]
) -> None:
    with pytest.raises(ValueError, match="limit must be positive"):
        institutions.list_institutions(**page)
