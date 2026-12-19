from __future__ import annotations

from shadowdesk.jobs.context import JobContext
from shadowdesk.jobs.models import EventLevel, EventType, Lane
from shadowdesk.jobs.queue import JobQueue


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_progress_is_thinned_but_log_lines_never_are(queue: JobQueue) -> None:
    job = queue.submit("demo", "x", {}, Lane.COMPUTE)
    clock = FakeClock()
    ctx = JobContext(queue, job.id, monotonic=clock)
    for i in range(10):  # ten updates within 0.1 s: one survives
        clock.now = i * 0.01
        ctx.progress(i / 100, f"step {i}")
    clock.now = 0.5
    ctx.progress(0.5, "later")
    ctx.report("a log line", progress=0.6)
    ctx.report("a warning", level=EventLevel.WARN)
    ctx.progress(1.0, "finished")  # completion is never dropped

    events = queue.events_since(job.id)
    progress = [e.message for e in events if e.type is EventType.PROGRESS]
    logs = [e.message for e in events if e.type is EventType.LOG]
    assert progress == ["step 0", "later", "finished"]
    assert logs == ["a log line", "a warning"]
    record = queue.get(job.id)
    assert record is not None and record.progress == 1.0


def test_cancel_request_is_noticed_within_the_check_interval(queue: JobQueue) -> None:
    job = queue.submit("demo", "x", {}, Lane.COMPUTE)
    queue.claim(Lane.COMPUTE, "w")
    clock = FakeClock()
    ctx = JobContext(queue, job.id, monotonic=clock)
    assert not ctx.cancel_requested
    queue.cancel(job.id)
    assert not ctx.cancel_requested  # cached until the interval elapses
    clock.now = 1.0
    assert ctx.cancel_requested
