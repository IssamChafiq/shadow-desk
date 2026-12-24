"""The durable queue: claims, lanes, cancellation, crash recovery, migrations."""

from __future__ import annotations

import datetime as dt
import threading

from sqlalchemy import inspect, update

from shadowdesk.db.engine import Database
from shadowdesk.db.migrate import current_revision, head_revision, upgrade
from shadowdesk.db.models import Job
from shadowdesk.jobs.models import EventLevel, EventType, JobState, Lane
from shadowdesk.jobs.queue import INTERRUPTED, JobQueue

UTC = dt.UTC


def test_migrations_create_the_schema_once(db: Database) -> None:
    assert current_revision(db) == head_revision() == "0005"
    assert upgrade(db) == "0005"  # idempotent
    with db.read() as conn:
        tables = set(inspect(conn).get_table_names())
        mode = conn.exec_driver_sql("PRAGMA journal_mode").scalar()
    assert {"jobs", "job_events", "workers", "runs", "paper_accounts", "journal_entries"} <= tables
    assert {"trials", "studies", "vault_unlocks"} <= tables
    assert mode == "wal"


def test_submit_claim_record_finish(queue: JobQueue) -> None:
    job = queue.submit("demo", "Demo job", {"x": 1}, Lane.COMPUTE)
    assert job.state is JobState.QUEUED and job.lane is Lane.COMPUTE
    assert [e.type for e in job.events] == [EventType.STATE]

    claimed = queue.claim(Lane.COMPUTE, "w1")
    assert claimed is not None and claimed.id == job.id and claimed.payload == {"x": 1}
    assert queue.claim(Lane.COMPUTE, "w1") is None  # nothing left
    queue.record(job.id, "halfway", type=EventType.PROGRESS, progress=0.5)
    queue.record(job.id, "careful", level=EventLevel.WARN)
    assert queue.finish(job.id, JobState.SUCCEEDED, "Done", result={"answer": 42})
    assert not queue.finish(job.id, JobState.FAILED, "again")  # final states are final

    done = queue.get(job.id)
    assert done is not None and done.state is JobState.SUCCEEDED and done.progress == 1.0
    assert done.result == {"answer": 42} and done.started_at and done.finished_at
    assert [e.message for e in done.events] == ["Queued", "Started", "halfway", "careful", "Done"]
    assert done.events[-1].state is JobState.SUCCEEDED
    ids = [e.id for e in done.events]
    assert ids == sorted(ids)
    assert [e.message for e in queue.events_since(job.id, after=ids[2])] == ["careful", "Done"]
    assert queue.counts() == {JobState.SUCCEEDED: 1}


def test_lanes_are_independent_and_oldest_first(queue: JobQueue) -> None:
    first = queue.submit("demo", "first", {}, Lane.COMPUTE)
    second = queue.submit("demo", "second", {}, Lane.COMPUTE)
    data = queue.submit("refresh", "data", {}, Lane.DATA)
    claimed_data = queue.claim(Lane.DATA, "w")
    assert claimed_data is not None and claimed_data.id == data.id
    claimed = [queue.claim(Lane.COMPUTE, "w"), queue.claim(Lane.COMPUTE, "w")]
    assert [c.id for c in claimed if c] == [first.id, second.id]
    listed = queue.recent(10, states=[JobState.RUNNING], kind="demo")
    assert {j.id for j in listed} == {first.id, second.id} and listed[0].events == []


def test_concurrent_claims_never_share_a_job(queue: JobQueue) -> None:
    jobs = {queue.submit("demo", f"job {i}", {}, Lane.COMPUTE).id for i in range(40)}
    claimed: list[str] = []
    lock = threading.Lock()

    def claimer(worker: str) -> None:
        while (job := queue.claim(Lane.COMPUTE, worker)) is not None:
            with lock:
                claimed.append(job.id)

    threads = [threading.Thread(target=claimer, args=(f"w{i}",)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(claimed) == sorted(jobs)  # every job exactly once


def test_cancel_queued_now_and_running_by_request(queue: JobQueue) -> None:
    running = queue.submit("demo", "running", {}, Lane.COMPUTE)
    queued = queue.submit("demo", "queued", {}, Lane.DATA)
    queue.claim(Lane.COMPUTE, "w")

    cancelled = queue.cancel(queued.id)
    assert cancelled is not None and cancelled.state is JobState.CANCELLED
    assert cancelled.events[-1].message == "Cancelled before start"
    asked = queue.cancel(running.id)
    assert asked is not None and asked.state is JobState.RUNNING and asked.cancel_requested
    assert queue.cancel_requested(running.id)
    queue.cancel(running.id)  # asking twice logs once
    events = queue.get(running.id)
    assert events is not None
    assert [e.message for e in events.events].count("Cancel requested") == 1
    assert queue.cancel("nope") is None and queue.get("nope") is None


def test_stale_running_jobs_fail_as_interrupted_and_live_ones_survive(
    queue: JobQueue, db: Database
) -> None:
    stale = queue.submit("demo", "stale", {}, Lane.COMPUTE)
    alive = queue.submit("demo", "alive", {}, Lane.COMPUTE)
    waiting = queue.submit("demo", "waiting", {}, Lane.DATA)
    queue.claim(Lane.COMPUTE, "dead-worker")
    queue.claim(Lane.COMPUTE, "live-worker")
    old = dt.datetime.now(UTC) - dt.timedelta(minutes=5)
    with db.write() as conn:
        conn.execute(update(Job).where(Job.id == stale.id).values(heartbeat_at=old))
    assert queue.heartbeat("live-worker") == 1

    assert queue.reap_stale(dt.timedelta(seconds=30)) == [stale.id]
    failed = queue.get(stale.id)
    assert failed is not None and failed.state is JobState.FAILED and failed.error == INTERRUPTED
    assert queue.state(alive.id) is JobState.RUNNING
    assert queue.state(waiting.id) is JobState.QUEUED  # queued jobs wait for the next worker


def test_worker_registry_and_shutdown_cancel(queue: JobQueue) -> None:
    queue.register_worker("w1", pid=1, processes=3)
    queue.register_worker("w2", pid=2, processes=3)
    assert queue.live_workers(dt.timedelta(seconds=30)) == 2
    queue.unregister_worker("w2")
    assert queue.live_workers(dt.timedelta(seconds=30)) == 1
    assert queue.live_workers(dt.timedelta(seconds=-1)) == 0  # stale rows are dropped

    job = queue.submit("demo", "x", {}, Lane.COMPUTE)
    queue.claim(Lane.COMPUTE, "w1")
    assert queue.cancel_running("w1", "shutting down") == 1
    assert queue.cancel_requested(job.id)
