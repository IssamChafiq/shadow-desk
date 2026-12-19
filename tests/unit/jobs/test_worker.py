"""The worker loop with a thread pool: outcomes, lane limits, shutdown, crash handling."""

from __future__ import annotations

import datetime as dt
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any

import pytest

from shadowdesk.jobs import handlers
from shadowdesk.jobs.context import JobContext
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.models import EventLevel, JobRecord, JobState, Lane
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.jobs.worker import SHUTDOWN_MESSAGE, Worker
from shadowdesk.services import Services
from shadowdesk.settings import WorkerSettings

FAST = WorkerSettings(processes=2, poll_interval_s=0.01, heartbeat_s=0.05, stale_after_s=30)
gate = threading.Event()
running_now: list[str] = []
peak = [0]
lock = threading.Lock()


def _ok(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    ctx.report("working", progress=0.5)
    return {"echo": payload["value"]}


def _boom(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    raise RuntimeError("provider exploded")


def _wait(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    with lock:
        running_now.append(ctx.job_id)
        peak[0] = max(peak[0], len(running_now))
    try:
        while not gate.is_set():
            ctx.raise_if_cancelled()
            time.sleep(0.01)
    finally:
        with lock:
            running_now.remove(ctx.job_id)
    return {}


@pytest.fixture(autouse=True)
def test_handlers(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    gate.clear()
    peak[0] = 0
    monkeypatch.setitem(handlers.HANDLERS, "ok", _ok)
    monkeypatch.setitem(handlers.HANDLERS, "boom", _boom)
    monkeypatch.setitem(handlers.HANDLERS, "wait", _wait)
    yield
    gate.set()


def _worker(services: Services, settings: WorkerSettings = FAST) -> Worker:
    return Worker(
        services.queue,
        settings=settings,
        execute=partial(execute_job, services),
        executor=ThreadPoolExecutor(max_workers=settings.processes + 1),
    )


def _wait_for(queue: JobQueue, job_id: str, *states: JobState, timeout: float = 10) -> JobRecord:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = queue.get(job_id)
        if job is not None and job.state in states:
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} never reached {states}")


def test_success_failure_and_unknown_kind(services: Services) -> None:
    q = services.queue
    worker = _worker(services)
    worker.start()
    try:
        ok = q.submit("ok", "fine", {"value": 7}, Lane.COMPUTE)
        bad = q.submit("boom", "broken", {}, Lane.COMPUTE)
        odd = q.submit("mystery", "unknown", {}, Lane.DATA)
        done = _wait_for(q, ok.id, JobState.SUCCEEDED)
        assert done.result == {"echo": 7} and done.progress == 1.0
        failed = _wait_for(q, bad.id, JobState.FAILED)
        assert failed.error == "provider exploded"
        assert failed.events[-1].message == "Failed: provider exploded"
        assert failed.events[-1].level is EventLevel.ERROR
        unknown = _wait_for(q, odd.id, JobState.FAILED)
        assert unknown.error == "unknown job kind 'mystery'"
    finally:
        worker.stop()


def test_lane_limit_and_cancel(services: Services) -> None:
    q = services.queue
    worker = _worker(services)
    worker.start()
    try:
        jobs = [q.submit("wait", f"w{i}", {}, Lane.COMPUTE) for i in range(4)]
        _wait_for(q, jobs[0].id, JobState.RUNNING)
        _wait_for(q, jobs[1].id, JobState.RUNNING)
        time.sleep(0.2)
        assert q.state(jobs[2].id) is JobState.QUEUED  # the compute lane is full (2)
        q.cancel(jobs[0].id)
        assert _wait_for(q, jobs[0].id, JobState.CANCELLED).events[-1].message == "Cancelled"
        _wait_for(q, jobs[2].id, JobState.RUNNING)  # the freed slot is taken
        gate.set()
        for job in jobs[1:]:
            _wait_for(q, job.id, JobState.SUCCEEDED)
        assert peak[0] == 2
    finally:
        worker.stop()


def test_shutdown_cancels_running_jobs_and_keeps_queued_ones(services: Services) -> None:
    q = services.queue
    worker = _worker(services, FAST.model_copy(update={"processes": 1}))
    worker.start()
    running = q.submit("wait", "running", {}, Lane.COMPUTE)
    queued = q.submit("wait", "queued", {}, Lane.COMPUTE)
    _wait_for(q, running.id, JobState.RUNNING)
    worker.stop()
    stopped = q.get(running.id)
    assert stopped is not None and stopped.state is JobState.CANCELLED
    assert SHUTDOWN_MESSAGE in [e.message for e in stopped.events]
    assert q.state(queued.id) is JobState.QUEUED  # picked up by the next worker
    assert q.live_workers(dt.timedelta(seconds=30)) == 0  # the worker unregistered itself


def test_a_dead_job_process_fails_the_job(services: Services) -> None:
    q = services.queue

    def crashing_execute(job_id: str, kind: str, payload: dict[str, Any]) -> None:
        raise OSError("process vanished")  # what a broken process pool raises

    worker = Worker(
        q, settings=FAST, execute=crashing_execute, executor=ThreadPoolExecutor(max_workers=2)
    )
    worker.start()
    try:
        job = q.submit("ok", "x", {"value": 1}, Lane.COMPUTE)
        failed = _wait_for(q, job.id, JobState.FAILED)
        assert failed.error == "Failed: worker process error (process vanished)"
    finally:
        worker.stop()


def test_worker_ticks_its_scheduler_and_survives_its_errors(services: Services) -> None:
    class Flaky:
        def __init__(self) -> None:
            self.calls: list[dt.datetime] = []

        def tick(self, now: dt.datetime) -> None:
            self.calls.append(now)
            raise RuntimeError("scheduler slip")

    flaky = Flaky()
    worker = Worker(
        services.queue,
        settings=FAST,
        execute=partial(execute_job, services),
        executor=ThreadPoolExecutor(max_workers=FAST.processes + 1),
        scheduler=flaky,
    )
    try:
        worker.tick()
        worker.tick()  # throttled: the scheduler is not asked again this soon
        job = services.queue.submit("ok", "still runs", {"value": 1}, Lane.COMPUTE)
        worker.tick()
        _wait_for(services.queue, job.id, JobState.SUCCEEDED)
    finally:
        worker.executor.shutdown(wait=True)
    assert len(flaky.calls) == 1 and flaky.calls[0].tzinfo is not None
