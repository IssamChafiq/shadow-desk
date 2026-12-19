"""The durable job queue in SQLite.

A job is a row: a ``kind``, a JSON ``payload`` and a lane. The API submits
jobs; a worker claims them one at a time with an atomic update, runs them,
and records every progress line as a row of ``job_events``. Because all of
it lives in the database, queued jobs survive restarts of the API and of the
worker, and any process can read a job's progress.

State changes (claim, cancel, finish) happen in ``BEGIN IMMEDIATE``
transactions, so two workers can never claim the same job and a job never
finishes twice.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Row, delete, func, insert, literal_column, select, update

from shadowdesk.db.engine import Database
from shadowdesk.db.models import Job, JobEventRow, WorkerRow
from shadowdesk.jobs.models import (
    TERMINAL,
    EventLevel,
    EventType,
    JobEvent,
    JobRecord,
    JobState,
    Lane,
)

Clock = Callable[[], dt.datetime]

#: Events included in ``GET /jobs/{id}`` (the SSE stream has them all).
EVENTS_IN_RECORD = 500
INTERRUPTED = "Interrupted: the worker stopped before the job finished (start it again)"


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    id: str
    kind: str
    lane: Lane
    payload: dict[str, Any]


def _event(row: Row[Any]) -> JobEvent:
    return JobEvent(
        id=row.id,
        at=row.at,
        type=EventType(row.type),
        level=EventLevel(row.level),
        message=row.message,
        progress=row.progress,
        state=JobState(row.state) if row.state else None,
    )


def _record(row: Row[Any], events: list[JobEvent]) -> JobRecord:
    return JobRecord(
        id=row.id,
        kind=row.kind,
        title=row.title,
        lane=Lane(row.lane),
        state=JobState(row.state),
        progress=row.progress,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        cancel_requested=row.cancel_requested,
        events=events,
        result=row.result,
        error=row.error,
    )


_JOB_COLUMNS = (
    Job.id,
    Job.kind,
    Job.title,
    Job.lane,
    Job.state,
    Job.progress,
    Job.created_at,
    Job.started_at,
    Job.finished_at,
    Job.cancel_requested,
    Job.result,
    Job.error,
)


class JobQueue:
    def __init__(self, db: Database, clock: Clock = utc_now) -> None:
        self.db = db
        self.clock = clock

    # ------------------------------------------------------------------ API side

    def submit(self, kind: str, title: str, payload: dict[str, Any], lane: Lane) -> JobRecord:
        job_id = uuid.uuid4().hex
        now = self.clock()
        with self.db.write() as conn:
            conn.execute(
                insert(Job).values(
                    id=job_id,
                    kind=kind,
                    title=title,
                    lane=lane.value,
                    payload=payload,
                    state=JobState.QUEUED.value,
                    progress=0.0,
                    created_at=now,
                    cancel_requested=False,
                )
            )
            self._add_event(conn, job_id, EventType.STATE, "Queued", state=JobState.QUEUED)
        record = self.get(job_id)
        if record is None:
            raise RuntimeError(f"job {job_id} vanished right after it was queued")
        return record

    def submit_once(
        self, kind: str, title: str, payload: dict[str, Any], lane: Lane, key: str
    ) -> JobRecord | None:
        """Queue a job unless one of this ``kind`` with the same ``key`` ever existed.

        The check and the insert share one write transaction (SQLite allows one
        writer at a time), so two workers that both decide to enqueue cannot both
        succeed. Returns ``None`` when the key was already taken.
        """
        job_id = uuid.uuid4().hex
        now = self.clock()
        with self.db.write() as conn:
            taken = conn.execute(
                select(Job.id)
                .where(Job.kind == kind, Job.payload["key"].as_string() == key)
                .limit(1)
            ).first()
            if taken is not None:
                return None
            conn.execute(
                insert(Job).values(
                    id=job_id,
                    kind=kind,
                    title=title,
                    lane=lane.value,
                    payload={**payload, "key": key},
                    state=JobState.QUEUED.value,
                    progress=0.0,
                    created_at=now,
                    cancel_requested=False,
                )
            )
            self._add_event(conn, job_id, EventType.STATE, "Queued", state=JobState.QUEUED)
        return self.get(job_id)

    def state_of_key(self, kind: str, key: str) -> JobState | None:
        """The state of the job queued under ``key`` by :meth:`submit_once`, if any."""
        with self.db.read() as conn:
            state = conn.execute(
                select(Job.state).where(Job.kind == kind, Job.payload["key"].as_string() == key)
            ).scalar()
        return None if state is None else JobState(state)

    def get(self, job_id: str, events: int = EVENTS_IN_RECORD) -> JobRecord | None:
        with self.db.read() as conn:
            row = conn.execute(select(*_JOB_COLUMNS).where(Job.id == job_id)).first()
            if row is None:
                return None
            latest = (
                select(JobEventRow)
                .where(JobEventRow.job_id == job_id)
                .order_by(JobEventRow.id.desc())
                .limit(events)
            )
            rows = list(conn.execute(latest))
        return _record(row, [_event(r) for r in reversed(rows)])

    def recent(
        self,
        limit: int = 20,
        *,
        states: Sequence[JobState] | None = None,
        kind: str | None = None,
    ) -> list[JobRecord]:
        """Most recent first, without events."""
        query = select(*_JOB_COLUMNS).order_by(
            Job.created_at.desc(), literal_column("rowid").desc()
        )
        if states:
            query = query.where(Job.state.in_([s.value for s in states]))
        if kind:
            query = query.where(Job.kind == kind)
        with self.db.read() as conn:
            return [_record(row, []) for row in conn.execute(query.limit(limit))]

    def cancel(self, job_id: str) -> JobRecord | None:
        """Cancel a queued job now, or ask a running one to stop after its current step."""
        with self.db.write() as conn:
            state = conn.execute(select(Job.state).where(Job.id == job_id)).scalar()
            if state is None:
                return None
            if state == JobState.QUEUED.value:
                self._finish(conn, job_id, JobState.CANCELLED, "Cancelled before start")
            elif state == JobState.RUNNING.value:
                flagged = conn.execute(
                    update(Job)
                    .where(Job.id == job_id, Job.cancel_requested.is_(False))
                    .values(cancel_requested=True)
                ).rowcount
                if flagged:
                    self._add_event(
                        conn, job_id, EventType.LOG, "Cancel requested", level=EventLevel.WARN
                    )
        return self.get(job_id)

    def events_since(self, job_id: str, after: int = 0, limit: int = 500) -> list[JobEvent]:
        query = (
            select(JobEventRow)
            .where(JobEventRow.job_id == job_id, JobEventRow.id > after)
            .order_by(JobEventRow.id)
            .limit(limit)
        )
        with self.db.read() as conn:
            return [_event(r) for r in conn.execute(query)]

    def counts(self) -> dict[JobState, int]:
        """Number of jobs in each state."""
        query = select(Job.state, func.count()).group_by(Job.state)
        with self.db.read() as conn:
            return {JobState(state): int(n) for state, n in conn.execute(query)}

    def state(self, job_id: str) -> JobState | None:
        with self.db.read() as conn:
            value = conn.execute(select(Job.state).where(Job.id == job_id)).scalar()
        return JobState(value) if value else None

    # --------------------------------------------------------------- worker side

    def claim(self, lane: Lane, worker_id: str) -> ClaimedJob | None:
        """Take the oldest queued job of ``lane`` and mark it running for ``worker_id``."""
        now = self.clock()
        oldest = (
            select(Job.id)
            .where(Job.state == JobState.QUEUED.value, Job.lane == lane.value)
            .order_by(Job.created_at, literal_column("rowid"))
            .limit(1)
            .scalar_subquery()
        )
        with self.db.write() as conn:
            row = conn.execute(
                update(Job)
                .where(Job.id == oldest)
                .values(
                    state=JobState.RUNNING.value,
                    started_at=now,
                    worker_id=worker_id,
                    heartbeat_at=now,
                )
                .returning(Job.id, Job.kind, Job.payload)
            ).first()
            if row is None:
                return None
            self._add_event(conn, row.id, EventType.STATE, "Started", state=JobState.RUNNING)
        return ClaimedJob(id=row.id, kind=row.kind, lane=lane, payload=row.payload)

    def register_worker(self, worker_id: str, *, pid: int, processes: int) -> None:
        now = self.clock()
        with self.db.write() as conn:
            conn.execute(
                insert(WorkerRow).values(
                    id=worker_id, pid=pid, processes=processes, started_at=now, heartbeat_at=now
                )
            )

    def unregister_worker(self, worker_id: str) -> None:
        with self.db.write() as conn:
            conn.execute(delete(WorkerRow).where(WorkerRow.id == worker_id))

    def heartbeat(self, worker_id: str) -> int:
        """Prove ``worker_id`` is alive, for itself and its running jobs; return the jobs."""
        now = self.clock()
        with self.db.write() as conn:
            conn.execute(
                update(WorkerRow).where(WorkerRow.id == worker_id).values(heartbeat_at=now)
            )
            return conn.execute(
                update(Job)
                .where(Job.worker_id == worker_id, Job.state == JobState.RUNNING.value)
                .values(heartbeat_at=now)
            ).rowcount

    def live_workers(self, stale_after: dt.timedelta) -> int:
        """Workers whose heartbeat is recent; stale rows (crashed workers) are removed."""
        cutoff = self.clock() - stale_after
        with self.db.write() as conn:
            conn.execute(delete(WorkerRow).where(WorkerRow.heartbeat_at < cutoff))
            return int(conn.execute(select(func.count()).select_from(WorkerRow)).scalar_one())

    def cancel_running(self, worker_id: str, message: str) -> int:
        """Ask every running job of ``worker_id`` to stop (the worker is shutting down)."""
        with self.db.write() as conn:
            ids = list(
                conn.execute(
                    select(Job.id).where(
                        Job.worker_id == worker_id,
                        Job.state == JobState.RUNNING.value,
                        Job.cancel_requested.is_(False),
                    )
                ).scalars()
            )
            for job_id in ids:
                conn.execute(update(Job).where(Job.id == job_id).values(cancel_requested=True))
                self._add_event(conn, job_id, EventType.LOG, message, level=EventLevel.WARN)
        return len(ids)

    def reap_stale(self, stale_after: dt.timedelta) -> list[str]:
        """Fail running jobs whose worker stopped sending heartbeats.

        Such a job is never re-run silently: it ends ``failed`` with
        a reason, and the user decides whether to start it again.
        """
        cutoff = self.clock() - stale_after
        with self.db.write() as conn:
            stale = list(
                conn.execute(
                    select(Job.id).where(
                        Job.state == JobState.RUNNING.value,
                        func.coalesce(Job.heartbeat_at, Job.started_at) < cutoff,
                    )
                ).scalars()
            )
            for job_id in stale:
                self._finish(conn, job_id, JobState.FAILED, INTERRUPTED, error=INTERRUPTED)
        return stale

    def record(
        self,
        job_id: str,
        message: str,
        *,
        type: EventType = EventType.LOG,
        level: EventLevel = EventLevel.INFO,
        progress: float | None = None,
    ) -> None:
        """Append an event, and move the job's progress when one is given."""
        with self.db.write() as conn:
            if progress is not None:
                progress = min(max(progress, 0.0), 1.0)
                conn.execute(update(Job).where(Job.id == job_id).values(progress=progress))
            self._add_event(conn, job_id, type, message, level=level, progress=progress)

    def cancel_requested(self, job_id: str) -> bool:
        with self.db.read() as conn:
            return bool(conn.execute(select(Job.cancel_requested).where(Job.id == job_id)).scalar())

    def finish(
        self,
        job_id: str,
        state: JobState,
        message: str,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> bool:
        """Move a job to a final state; ``False`` if it had already finished."""
        with self.db.write() as conn:
            return self._finish(conn, job_id, state, message, result=result, error=error)

    # ------------------------------------------------------------------ internals

    def _finish(
        self,
        conn: Connection,
        job_id: str,
        state: JobState,
        message: str,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> bool:
        if state not in TERMINAL:
            raise ValueError(f"{state} is not a final state")
        values: dict[str, Any] = {
            "state": state.value,
            "finished_at": self.clock(),
            "result": result,
            "error": error,
        }
        if state is JobState.SUCCEEDED:
            values["progress"] = 1.0
        changed = conn.execute(
            update(Job)
            .where(Job.id == job_id, Job.state.not_in([s.value for s in TERMINAL]))
            .values(**values)
        ).rowcount
        if not changed:
            return False
        level = EventLevel.ERROR if state is JobState.FAILED else EventLevel.INFO
        self._add_event(conn, job_id, EventType.STATE, message, level=level, state=state)
        return True

    def _add_event(
        self,
        conn: Connection,
        job_id: str,
        type: EventType,
        message: str,
        *,
        level: EventLevel = EventLevel.INFO,
        progress: float | None = None,
        state: JobState | None = None,
    ) -> None:
        conn.execute(
            insert(JobEventRow).values(
                job_id=job_id,
                at=self.clock(),
                type=type.value,
                level=level.value,
                message=message,
                progress=progress,
                state=state.value if state else None,
            )
        )
