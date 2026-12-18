"""In-process background jobs with progress and cooperative cancellation.

Long operations (a data refresh now, backtests later) run off the request
thread, so the UI never blocks: ``POST`` returns a ``job_id`` and the UI polls
``GET /jobs/{id}``. This runner keeps jobs in memory inside the API process.
A later version replaces it with a durable SQLite queue, separate worker and SSE stream, behind the same ``JobRecord`` contract.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from enum import StrEnum
from typing import Any

import structlog
from pydantic import BaseModel, Field

from shadowdesk.log import get_logger

log = get_logger(__name__)

MAX_EVENTS = 500
MAX_JOBS_KEPT = 200


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED})


class EventLevel(StrEnum):
    INFO = "info"
    WARN = "warn"
    ERROR = "error"


class JobEvent(BaseModel):
    at: dt.datetime
    level: EventLevel
    message: str


class JobRecord(BaseModel):
    id: str
    kind: str
    title: str
    state: JobState
    progress: float = Field(ge=0, le=1, description="Fraction done, 0 to 1.")
    created_at: dt.datetime
    started_at: dt.datetime | None = None
    finished_at: dt.datetime | None = None
    cancel_requested: bool = False
    events: list[JobEvent] = Field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None


class JobCancelledError(Exception):
    """Raised inside a job when the user asked to cancel it."""


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class JobContext:
    """Handed to a job function so it can report progress and honour cancellation."""

    def __init__(self, runner: JobRunner, job_id: str) -> None:
        self._runner = runner
        self.job_id = job_id

    def report(
        self, message: str, *, progress: float | None = None, level: EventLevel = EventLevel.INFO
    ) -> None:
        self._runner._event(self.job_id, message, level=level, progress=progress)

    @property
    def cancel_requested(self) -> bool:
        return self._runner._cancel_requested(self.job_id)

    def raise_if_cancelled(self) -> None:
        if self.cancel_requested:
            raise JobCancelledError


JobFn = Callable[[JobContext], dict[str, Any]]


class JobRunner:
    def __init__(self, max_workers: int = 1) -> None:
        # One worker by default: refreshes write to the same files and share a rate limit.
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="job")
        self._jobs: dict[str, JobRecord] = {}
        self._futures: dict[str, Future[None]] = {}
        self._lock = threading.Lock()

    def submit(self, kind: str, title: str, fn: JobFn) -> JobRecord:
        job = JobRecord(
            id=uuid.uuid4().hex,
            kind=kind,
            title=title,
            state=JobState.QUEUED,
            progress=0.0,
            created_at=_now(),
        )
        with self._lock:
            self._jobs[job.id] = job
            self._prune()
            self._futures[job.id] = self._pool.submit(self._run, job.id, fn)
        log.info("job_submitted", job_id=job.id, kind=kind)
        return self.get(job.id) or job

    def get(self, job_id: str) -> JobRecord | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def list(self, limit: int = 20) -> list[JobRecord]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
            return [j.model_copy(deep=True) for j in jobs[:limit]]

    def cancel(self, job_id: str) -> JobRecord | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            future = self._futures.get(job_id)
            if job.state is JobState.QUEUED and future is not None and future.cancel():
                job.state = JobState.CANCELLED
                job.finished_at = _now()
                job.events.append(
                    JobEvent(at=_now(), level=EventLevel.WARN, message="Cancelled before start")
                )
            elif job.state not in TERMINAL:
                # Running, or about to run: the job checks this flag between steps.
                job.cancel_requested = True
                job.events.append(
                    JobEvent(at=_now(), level=EventLevel.WARN, message="Cancel requested")
                )
            return job.model_copy(deep=True)

    def wait(self, job_id: str, timeout: float | None = None) -> JobRecord | None:
        future = self._futures.get(job_id)
        if future is not None:
            # The job body records its own failure; here we only wait for it to end.
            with contextlib.suppress(Exception):
                future.result(timeout=timeout)
        return self.get(job_id)

    def shutdown(self) -> None:
        with self._lock:
            for job in self._jobs.values():
                if job.state is JobState.RUNNING:
                    job.cancel_requested = True
        self._pool.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ internals

    def _run(self, job_id: str, fn: JobFn) -> None:
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(job_id=job_id)
        with self._lock:
            job = self._jobs[job_id]
            job.state = JobState.RUNNING
            job.started_at = _now()
        ctx = JobContext(self, job_id)
        try:
            result = fn(ctx)
        except JobCancelledError:
            self._finish(job_id, JobState.CANCELLED, message="Cancelled")
        except Exception as exc:
            log.error("job_failed", job_id=job_id, exc_info=exc)
            self._finish(job_id, JobState.FAILED, message=f"Failed: {exc}", error=str(exc))
        else:
            state = JobState.CANCELLED if self._cancel_requested(job_id) else JobState.SUCCEEDED
            self._finish(
                job_id,
                state,
                message="Done" if state is JobState.SUCCEEDED else "Cancelled",
                result=result,
            )
        finally:
            structlog.contextvars.clear_contextvars()

    def _finish(
        self,
        job_id: str,
        state: JobState,
        *,
        message: str,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.state = state
            job.finished_at = _now()
            job.result = result
            job.error = error
            if state is JobState.SUCCEEDED:
                job.progress = 1.0
            level = EventLevel.ERROR if state is JobState.FAILED else EventLevel.INFO
            job.events.append(JobEvent(at=_now(), level=level, message=message))
        log.info("job_finished", job_id=job_id, state=state.value)

    def _event(
        self, job_id: str, message: str, *, level: EventLevel, progress: float | None
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.events.append(JobEvent(at=_now(), level=level, message=message))
            del job.events[:-MAX_EVENTS]
            if progress is not None:
                job.progress = min(max(progress, 0.0), 1.0)

    def _cancel_requested(self, job_id: str) -> bool:
        with self._lock:
            return self._jobs[job_id].cancel_requested

    def _prune(self) -> None:
        finished = sorted(
            (j for j in self._jobs.values() if j.state in TERMINAL), key=lambda j: j.created_at
        )
        for job in finished[: max(0, len(self._jobs) - MAX_JOBS_KEPT)]:
            self._jobs.pop(job.id, None)
            self._futures.pop(job.id, None)
