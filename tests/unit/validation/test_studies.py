"""Study store: state derived from the job, atomic results, ids."""

from __future__ import annotations

import datetime as dt

import pytest
from pydantic import BaseModel

from shadowdesk.db.engine import Database
from shadowdesk.jobs.models import JobState, Lane
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.settings import get_settings
from shadowdesk.validation.studies import (
    JOB_MISSING,
    NO_RESULT,
    StudyKind,
    StudyNotFoundError,
    StudyStore,
)

NOW = dt.datetime(2026, 1, 5, 12, 30, 15, tzinfo=dt.UTC)


class _Request(BaseModel):
    run_id: str
    start: dt.date


class _Result(BaseModel):
    value: float


@pytest.fixture
def store(db: Database) -> StudyStore:
    return StudyStore(get_settings().paths.db_path.parent / "studies", db)


def _create(
    store: StudyStore, kind: StudyKind = StudyKind.SWEEP, run: str = "r1", at: int = 0
) -> str:
    study = store.create(
        kind,
        family="a",
        base_run_id=run,
        label="fast x slow",
        request=_Request(run_id=run, start=dt.date(2024, 1, 2)),
        post_vault=True,
        now=NOW + dt.timedelta(seconds=at),
    )
    return study.study_id


def test_create_and_finish(store: StudyStore) -> None:
    study_id = _create(store)
    assert study_id.startswith("s-20260105-123015-")
    study = store.get(study_id)
    assert study.state is JobState.QUEUED and study.job_id is None and study.error is None
    assert study.kind is StudyKind.SWEEP and study.created_at == NOW and study.post_vault
    assert study.request == {"run_id": "r1", "start": "2024-01-02"}

    path = store.root / f"{study_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"value": 9}', encoding="utf-8", newline="\n")
    assert store.result(study_id, _Result) is None  # a file alone is not a result

    store.finish(study_id, _Result(value=1.5), NOW)
    done = store.get(study_id)
    assert done.state is JobState.SUCCEEDED and done.finished_at == NOW
    assert store.result(study_id, _Result) == _Result(value=1.5)


def test_state_follows_the_job(db: Database, store: StudyStore) -> None:
    queue = JobQueue(db)
    study_id = _create(store)
    job = queue.submit("study_sweep", "Sweep", {}, Lane.COMPUTE)
    store.attach_job(study_id, job.id)
    assert store.get(study_id).state is JobState.QUEUED
    assert queue.claim(Lane.COMPUTE, "w") is not None
    assert store.get(study_id).state is JobState.RUNNING
    queue.finish(job.id, JobState.FAILED, "Failed", error="boom")
    failed = store.get(study_id)
    assert failed.state is JobState.FAILED and failed.error == "boom"
    assert store.result(study_id, _Result) is None

    store.finish(study_id, _Result(value=1), NOW)  # finished wins over the job
    assert store.get(study_id).state is JobState.SUCCEEDED
    assert store.get(study_id).error is None


def test_job_without_a_result_or_missing_reads_as_failed(db: Database, store: StudyStore) -> None:
    queue = JobQueue(db)
    silent, lost = _create(store), _create(store, at=1)
    job = queue.submit("study_sweep", "Sweep", {}, Lane.COMPUTE)
    store.attach_job(silent, job.id)
    queue.finish(job.id, JobState.SUCCEEDED, "Done", result={"summary": "x"})
    store.attach_job(lost, "no-such-job")
    states = {s.study_id: (s.state, s.error) for s in store.list()}
    assert states == {
        silent: (JobState.FAILED, NO_RESULT),
        lost: (JobState.FAILED, JOB_MISSING),
    }


def test_list_filters_newest_first(store: StudyStore) -> None:
    first = _create(store)
    second = _create(store, StudyKind.ROBUSTNESS, at=1)
    third = _create(store, run="r2", at=1)
    assert [s.study_id for s in store.list()] == [third, second, first]
    assert [s.study_id for s in store.list(kind=StudyKind.SWEEP)] == [third, first]
    assert [s.study_id for s in store.list(base_run_id="r1")] == [second, first]
    assert [s.study_id for s in store.list(limit=1)] == [third]


@pytest.mark.parametrize("study_id", ["s-20260105-123015-abcdef", "../secrets", ""])
def test_unknown_ids(store: StudyStore, study_id: str) -> None:
    with pytest.raises(StudyNotFoundError):
        store.get(study_id)
    with pytest.raises(StudyNotFoundError):
        store.result(study_id, _Result)
    with pytest.raises(StudyNotFoundError):
        store.attach_job(study_id, "j")
    with pytest.raises(StudyNotFoundError):
        store.finish(study_id, _Result(value=1), NOW)
    assert not store.root.exists()
