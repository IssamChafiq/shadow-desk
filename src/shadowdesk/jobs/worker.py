"""The worker: claims queued jobs and runs them in parallel.

Each lane has a concurrency limit: backtests (``compute``) run up to
``worker.processes`` at once; data refreshes and paper sessions (``data``) one at a time, and
so do studies (``study``). The worker sends a heartbeat for itself and its running jobs, and
fails running jobs whose worker went silent (they are never re-run silently).

``shadowdesk worker`` runs jobs in spawned child processes; the API's embedded
mode (tests) runs the same loop with a thread pool.
"""

from __future__ import annotations

import datetime as dt
import multiprocessing
import os
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Executor, Future, ProcessPoolExecutor
from functools import partial
from typing import Any, Protocol

from shadowdesk.jobs.handlers import child_initializer, run_in_child
from shadowdesk.jobs.models import JobState, Lane
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.log import get_logger
from shadowdesk.settings import WorkerSettings

log = get_logger(__name__)


class Ticker(Protocol):
    """Something the worker runs on a timer: the paper-session scheduler."""

    def tick(self, now: dt.datetime) -> object: ...


ExecuteFn = Callable[[str, str, dict[str, Any]], Any]
SHUTDOWN_MESSAGE = "Cancelled: the worker is shutting down"
REAP_EVERY_S = 30.0
SCHEDULE_EVERY_S = 15.0


def new_worker_id() -> str:
    return f"w-{os.getpid()}-{uuid.uuid4().hex[:6]}"


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        *,
        settings: WorkerSettings,
        execute: ExecuteFn,
        executor: Executor,
        worker_id: str | None = None,
        scheduler: Ticker | None = None,
        clock: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.queue = queue
        self.settings = settings
        self.execute = execute
        self.executor = executor
        self.worker_id = worker_id or new_worker_id()
        self.limits = {Lane.COMPUTE: settings.processes, Lane.DATA: 1, Lane.STUDY: 1}
        self._running: dict[Lane, dict[str, Future[Any]]] = {lane: {} for lane in Lane}
        self._lock = threading.Lock()
        self._last_heartbeat = float("-inf")
        self._last_reap = float("-inf")
        self._last_schedule = float("-inf")
        self.scheduler = scheduler
        self.clock = clock or (lambda: dt.datetime.now(dt.UTC))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def stale_after(self) -> dt.timedelta:
        return dt.timedelta(seconds=self.settings.stale_after_s)

    def running(self) -> int:
        with self._lock:
            return sum(len(jobs) for jobs in self._running.values())

    # ------------------------------------------------------------------ loop

    def tick(self) -> int:
        """One pass: heartbeat and reap when due, then claim what the lanes allow."""
        now = time.monotonic()
        if now - self._last_heartbeat >= self.settings.heartbeat_s:
            self._last_heartbeat = now
            self.queue.heartbeat(self.worker_id)
        if now - self._last_reap >= min(REAP_EVERY_S, self.settings.stale_after_s):
            self._last_reap = now
            for job_id in self.queue.reap_stale(self.stale_after):
                log.warning("job_interrupted", job_id=job_id)
        if self.scheduler is not None and now - self._last_schedule >= SCHEDULE_EVERY_S:
            self._last_schedule = now
            try:
                self.scheduler.tick(self.clock())
            except Exception as exc:  # a scheduling slip must not stop jobs from running
                log.error("scheduler_tick_failed", exc_info=exc)
        claimed = 0
        for lane, limit in self.limits.items():
            while not self._stop.is_set():
                with self._lock:
                    if len(self._running[lane]) >= limit:
                        break
                job = self.queue.claim(lane, self.worker_id)
                if job is None:
                    break
                claimed += 1
                log.info("job_claimed", job_id=job.id, kind=job.kind, lane=lane.value)
                future = self.executor.submit(self.execute, job.id, job.kind, job.payload)
                with self._lock:
                    self._running[lane][job.id] = future
                future.add_done_callback(partial(self._done, lane, job.id))
        return claimed

    def run(self) -> None:
        """Loop until :meth:`stop` is called."""
        self.queue.register_worker(
            self.worker_id, pid=os.getpid(), processes=self.limits[Lane.COMPUTE]
        )
        log.info("worker_started", worker_id=self.worker_id, limits=self.limits)
        try:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception as exc:  # a locked or busy database must not kill the worker
                    log.error("worker_tick_failed", exc_info=exc)
                self._stop.wait(self.settings.poll_interval_s)
        finally:
            self._drain()

    def start(self) -> threading.Thread:
        """Run the loop on a background thread (the API's embedded mode)."""
        self._thread = threading.Thread(target=self.run, name="job-worker", daemon=True)
        self._thread.start()
        return self._thread

    def stop(self, timeout: float = 15.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    # ------------------------------------------------------------------ internals

    def _done(self, lane: Lane, job_id: str, future: Future[Any]) -> None:
        with self._lock:
            self._running[lane].pop(job_id, None)
        exc = future.exception() if not future.cancelled() else None
        if future.cancelled() or exc is not None:
            # The job body records its own outcome; landing here means its process died.
            reason = "the job was dropped at shutdown" if future.cancelled() else str(exc)
            message = f"Failed: worker process error ({reason})"
            if self.queue.finish(job_id, JobState.FAILED, message, error=message):
                log.error("job_process_failed", job_id=job_id, error=reason)

    def _drain(self, timeout: float = 10.0) -> None:
        """Stop cleanly: ask running jobs to cancel, give them a moment, then leave."""
        if self.running():
            self.queue.cancel_running(self.worker_id, SHUTDOWN_MESSAGE)
            deadline = time.monotonic() + timeout
            while self.running() and time.monotonic() < deadline:
                time.sleep(0.1)
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.queue.unregister_worker(self.worker_id)
        log.info("worker_stopped", worker_id=self.worker_id)


def process_executor(settings: WorkerSettings) -> ProcessPoolExecutor:
    """Child processes for jobs: one per compute slot plus one each for the data and study lanes."""
    return ProcessPoolExecutor(
        max_workers=settings.processes + 2,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=child_initializer,
    )


def process_worker(
    queue: JobQueue, settings: WorkerSettings, scheduler: Ticker | None = None
) -> Worker:
    return Worker(
        queue,
        settings=settings,
        execute=run_in_child,
        executor=process_executor(settings),
        scheduler=scheduler,
    )
