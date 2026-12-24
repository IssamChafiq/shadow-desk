"""What the API says about a job and its progress."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, Field


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED})


class Lane(StrEnum):
    """Jobs in one lane share a concurrency limit (see ``docs/JOBS.md``)."""

    COMPUTE = "compute"
    """CPU-bound backtests, run in parallel worker processes."""
    DATA = "data"
    """Data refreshes, one at a time: they write the same files and share rate limits."""
    STUDY = "study"
    """Sweeps, walk-forwards and robustness analyses, one at a time: each uses a process pool."""


class EventLevel(StrEnum):
    INFO = "info"
    WARN = "warn"
    ERROR = "error"


class EventType(StrEnum):
    LOG = "log"
    """A line for the job's log."""
    PROGRESS = "progress"
    """A progress update; may be thinned out when a job reports very often."""
    STATE = "state"
    """The job changed state (queued, running, finished)."""


class JobEvent(BaseModel):
    id: int = Field(description="Increasing id; the SSE event id.")
    at: dt.datetime
    type: EventType
    level: EventLevel
    message: str
    progress: float | None = Field(default=None, description="Fraction done after this event.")
    state: JobState | None = Field(default=None, description="New state, on state events.")


class JobRecord(BaseModel):
    id: str
    kind: str
    title: str
    lane: Lane
    state: JobState
    progress: float = Field(ge=0, le=1, description="Fraction done, 0 to 1.")
    created_at: dt.datetime
    started_at: dt.datetime | None = None
    finished_at: dt.datetime | None = None
    cancel_requested: bool = False
    events: list[JobEvent] = Field(
        default_factory=list,
        description="The latest events, oldest first (empty in job lists).",
    )
    result: dict[str, Any] | None = None
    error: str | None = None


class JobCancelledError(Exception):
    """Raised inside a job when the user asked to cancel it."""


class ProgressSink(Protocol):
    """What a job body uses to report progress and notice cancellation (a ``JobContext``)."""

    def report(
        self, message: str, *, progress: float | None = None, level: EventLevel = EventLevel.INFO
    ) -> None: ...

    def progress(self, fraction: float, message: str) -> None: ...

    @property
    def cancel_requested(self) -> bool: ...

    def raise_if_cancelled(self) -> None: ...
