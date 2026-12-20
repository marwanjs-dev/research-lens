"""IngestionRunRepository against a real MongoDB."""

from datetime import UTC, datetime

import pytest

from researchlens_backend.repositories import (
    IdentityConflict,
    IngestionCounters,
    IngestionRunRepository,
    RunStateError,
    SourceFailure,
)

pytestmark = pytest.mark.mongodb

CONFLICT = IdentityConflict(
    kind="shared_doi", openalex_id="W1", doi="10.5555/abc", other_openalex_id="W2"
)
FAILURE = SourceFailure(
    source="crossref", identifier="10.5555/abc", detail="ConnectTimeout"
)


def test_create(runs: IngestionRunRepository) -> None:
    run = runs.create("I91712215", year=2025, record_limit=20)

    assert len(run.run_id) == 32
    assert (run.institution_id, run.year, run.record_limit) == ("I91712215", 2025, 20)
    assert run.status == "running"
    assert run.started_at == datetime(2026, 1, 1, tzinfo=UTC)
    assert run.completed_at is None
    assert run.counters == IngestionCounters()
    assert (run.duplicate_ids, run.identity_conflicts, run.source_failures) == (
        (),
        (),
        (),
    )
    assert run.error is None
    assert runs.get(run.run_id) == run


def test_every_run_gets_its_own_id(runs: IngestionRunRepository) -> None:
    assert runs.create("I1").run_id != runs.create("I1").run_id


def test_unknown_run(runs: IngestionRunRepository) -> None:
    assert runs.get("missing") is None
    assert runs.list_runs() == ()


def test_progress_accumulates(runs: IngestionRunRepository) -> None:
    run_id = runs.create("I1").run_id

    runs.record_progress(
        run_id,
        IngestionCounters(retrieved=10, processed=9, inserted=9, invalid=1),
        source_failures=[FAILURE],
    )
    run = runs.record_progress(
        run_id,
        IngestionCounters(
            retrieved=10, processed=8, inserted=5, updated=2, unchanged=1, duplicates=2
        ),
        duplicate_ids=["W3", "W4"],
        identity_conflicts=[CONFLICT],
    )

    assert run.counters == IngestionCounters(
        retrieved=20,
        processed=17,
        inserted=14,
        updated=2,
        unchanged=1,
        duplicates=2,
        invalid=1,
    )
    assert run.duplicate_ids == ("W3", "W4")
    assert run.identity_conflicts == (CONFLICT,)
    assert run.source_failures == (FAILURE,)
    assert run.status == "running"
    assert runs.get(run_id) == run


def test_empty_progress_changes_nothing(runs: IngestionRunRepository) -> None:
    run = runs.create("I1")

    assert runs.record_progress(run.run_id, IngestionCounters()) == run


def test_successful_completion(runs: IngestionRunRepository) -> None:
    run_id = runs.create("I1").run_id
    runs.record_progress(run_id, IngestionCounters(retrieved=3, processed=3))

    run = runs.mark_completed(run_id)

    assert run.status == "completed"
    assert run.heartbeat_at == datetime(2026, 1, 1, 0, 1, tzinfo=UTC)
    assert run.completed_at == datetime(2026, 1, 1, 0, 2, tzinfo=UTC)
    assert run.error is None
    assert run.counters.processed == 3
    assert runs.get(run_id) == run


def test_partial_completion(runs: IngestionRunRepository) -> None:
    run_id = runs.create("I1").run_id

    run = runs.mark_partially_completed(run_id, "AutoReconnect while storing W9")

    assert run.status == "partially_completed"
    assert run.error == "AutoReconnect while storing W9"
    assert run.completed_at is not None


def test_failure(runs: IngestionRunRepository) -> None:
    run_id = runs.create("I1").run_id

    run = runs.mark_failed(run_id, "ServerSelectionTimeoutError while storing W1")

    assert run.status == "failed"
    assert run.error == "ServerSelectionTimeoutError while storing W1"
    assert run.completed_at is not None


def test_finished_run_cannot_be_changed(runs: IngestionRunRepository) -> None:
    run_id = runs.create("I1").run_id
    finished = runs.mark_failed(run_id, "boom")

    with pytest.raises(RunStateError):
        runs.mark_completed(run_id)
    with pytest.raises(RunStateError):
        runs.record_progress(run_id, IngestionCounters(inserted=1))
    with pytest.raises(RunStateError):
        runs.record_progress(run_id, IngestionCounters())
    assert runs.get(run_id) == finished


def test_unknown_run_cannot_be_updated(runs: IngestionRunRepository) -> None:
    with pytest.raises(RunStateError):
        runs.mark_completed("missing")
    with pytest.raises(RunStateError):
        runs.record_progress("missing", IngestionCounters())


def test_history_is_newest_first_and_filterable(runs: IngestionRunRepository) -> None:
    first = runs.create("I1")
    other = runs.create("I2")
    latest = runs.create("I1")

    def ids(**options: object) -> list[str]:
        return [run.run_id for run in runs.list_runs(**options)]  # type: ignore[arg-type]

    assert ids() == [latest.run_id, other.run_id, first.run_id]
    assert ids(institution_id="I1") == [latest.run_id, first.run_id]
    assert ids(institution_id="I1", limit=1, offset=1) == [first.run_id]
    assert ids(institution_id="I404") == []


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (10, -1)])
def test_invalid_page_is_rejected(
    runs: IngestionRunRepository, limit: int, offset: int
) -> None:
    with pytest.raises(ValueError, match="limit must be positive"):
        runs.list_runs(limit=limit, offset=offset)
