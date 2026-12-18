from __future__ import annotations

import threading
from typing import Any

from shadowdesk.jobs.runner import EventLevel, JobContext, JobRunner, JobState


def test_successful_job_reports_progress_and_result() -> None:
    runner = JobRunner()

    def body(ctx: JobContext) -> dict[str, Any]:
        ctx.report("half", progress=0.5)
        ctx.report("careful", level=EventLevel.WARN)
        return {"answer": 42}

    job = runner.submit("test", "Test job", body)
    done = runner.wait(job.id, timeout=10)
    assert done is not None
    assert done.state is JobState.SUCCEEDED and done.progress == 1.0
    assert done.result == {"answer": 42}
    assert [e.message for e in done.events] == ["half", "careful", "Done"]
    assert done.started_at is not None and done.finished_at is not None
    assert runner.list()[0].id == job.id
    runner.shutdown()


def test_failing_job_records_the_error() -> None:
    runner = JobRunner()

    def body(ctx: JobContext) -> dict[str, Any]:
        raise RuntimeError("provider exploded")

    done = runner.wait(runner.submit("test", "Bad", body).id, timeout=10)
    assert done is not None and done.state is JobState.FAILED
    assert done.error == "provider exploded"
    assert done.events[-1].level is EventLevel.ERROR
    runner.shutdown()


def test_cancel_running_and_queued_jobs() -> None:
    runner = JobRunner(max_workers=1)
    started, release = threading.Event(), threading.Event()

    def slow(ctx: JobContext) -> dict[str, Any]:
        started.set()
        release.wait(10)
        ctx.raise_if_cancelled()
        return {}

    running = runner.submit("test", "Slow", slow)
    queued = runner.submit("test", "Queued", lambda ctx: {})
    assert started.wait(10)
    cancelled_queued = runner.cancel(queued.id)
    assert cancelled_queued is not None and cancelled_queued.state is JobState.CANCELLED
    asked = runner.cancel(running.id)
    assert asked is not None and asked.cancel_requested
    release.set()
    done = runner.wait(running.id, timeout=10)
    assert done is not None and done.state is JobState.CANCELLED
    assert runner.cancel("nope") is None and runner.get("nope") is None
    runner.shutdown()
