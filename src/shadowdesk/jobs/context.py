"""What a running job sees: a way to report progress and to notice a cancel request."""

from __future__ import annotations

import time
from collections.abc import Callable

from shadowdesk.jobs.models import EventLevel, EventType, JobCancelledError
from shadowdesk.jobs.queue import JobQueue

#: At most this many plain progress updates per second reach the database.
PROGRESS_PER_SECOND = 5.0
#: A cancel request is noticed within this many seconds.
CANCEL_CHECK_S = 0.25


class JobContext:
    """Reports progress to the queue and answers "was I asked to stop?".

    :meth:`report` records a log line, always. :meth:`progress` moves the progress
    bar with a transient label ("Simulated through 2015-03-02") and is thinned
    to :data:`PROGRESS_PER_SECOND`, so a fast job cannot flood the database.
    """

    def __init__(
        self,
        queue: JobQueue,
        job_id: str,
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.queue = queue
        self.job_id = job_id
        self._monotonic = monotonic
        self._last_progress = float("-inf")
        self._last_cancel_check = float("-inf")
        self._cancelled = False

    def report(
        self, message: str, *, progress: float | None = None, level: EventLevel = EventLevel.INFO
    ) -> None:
        """Record a log line (never dropped), optionally moving the progress bar."""
        self.queue.record(self.job_id, message, level=level, progress=progress)

    def progress(self, fraction: float, message: str) -> None:
        """Move the progress bar; an update arriving too soon after the last one is skipped."""
        now = self._monotonic()
        if now - self._last_progress < 1 / PROGRESS_PER_SECOND and fraction < 1:
            return
        self._last_progress = now
        self.queue.record(self.job_id, message, type=EventType.PROGRESS, progress=fraction)

    @property
    def cancel_requested(self) -> bool:
        if self._cancelled:
            return True
        now = self._monotonic()
        if now - self._last_cancel_check >= CANCEL_CHECK_S:
            self._last_cancel_check = now
            self._cancelled = self.queue.cancel_requested(self.job_id)
        return self._cancelled

    def raise_if_cancelled(self) -> None:
        if self.cancel_requested:
            raise JobCancelledError
