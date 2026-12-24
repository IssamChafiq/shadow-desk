from __future__ import annotations

import time
from collections.abc import AsyncIterable
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent

from shadowdesk.api.deps import JobQueueDep
from shadowdesk.jobs.models import TERMINAL, EventType, JobRecord, JobState

router = APIRouter(prefix="/jobs", tags=["jobs"])

#: How often the stream looks for new events (the worker writes them to SQLite).
STREAM_POLL_S = 0.25
#: A comment line is sent this often when nothing happens, so idle proxies keep the stream.
KEEPALIVE_S = 15.0


def _not_found(job_id: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown job {job_id}")


@router.get("", operation_id="listJobs")
def list_jobs(
    jobs: JobQueueDep,
    limit: int = Query(default=20, ge=1, le=200),
    state: Annotated[list[JobState] | None, Query(description="Only jobs in these states.")] = None,
    kind: str | None = None,
) -> list[JobRecord]:
    """Most recent jobs first, without their events (``GET /jobs/{id}`` has them)."""
    return jobs.recent(limit, states=state, kind=kind)


@router.get("/{job_id}", operation_id="getJob")
def get_job(jobs: JobQueueDep, job_id: str) -> JobRecord:
    """A job with its latest events."""
    job = jobs.get(job_id)
    if job is None:
        raise _not_found(job_id)
    return job


@router.post("/{job_id}/cancel", operation_id="cancelJob")
def cancel_job(jobs: JobQueueDep, job_id: str) -> JobRecord:
    """Cancel a queued job, or ask a running one to stop after its current step."""
    job = jobs.cancel(job_id)
    if job is None:
        raise _not_found(job_id)
    return job


def _existing_job(jobs: JobQueueDep, job_id: str) -> str:
    # Checked before the stream starts, so an unknown id is a plain 404 problem.
    if jobs.state(job_id) is None:
        raise _not_found(job_id)
    return job_id


@router.get("/{job_id}/events", operation_id="streamJobEvents", response_class=EventSourceResponse)
async def stream_job_events(
    request: Request,
    jobs: JobQueueDep,
    job_id: Annotated[str, Depends(_existing_job)],
    last_event_id: Annotated[
        str | None,
        Header(alias="Last-Event-ID", description="Resume after this event (sent by browsers)."),
    ] = None,
    after: Annotated[int, Query(ge=0, description="Start after this event id.")] = 0,
) -> AsyncIterable[ServerSentEvent]:
    """Live progress of a job as Server-Sent Events.

    Each event's ``data`` is a ``JobEvent`` and its SSE ``event`` field is the
    event type (``log``, ``progress`` or ``state``). The stream replays events
    after ``Last-Event-ID`` (or ``after``), follows the job live, and ends after
    the event that moves the job to a final state.
    """
    cursor = after
    if last_event_id is not None and last_event_id.isdigit():
        cursor = max(cursor, int(last_event_id))
    last_sent = time.monotonic()
    while True:
        # Read before the events: a job that ends between the two reads is then
        # seen as still running, and its final events go out on the next pass.
        state = await run_in_threadpool(jobs.state, job_id)
        events = await run_in_threadpool(jobs.events_since, job_id, cursor)
        for event in events:
            cursor = event.id
            last_sent = time.monotonic()
            yield ServerSentEvent(data=event, event=event.type.value, id=str(event.id))
            if event.type is EventType.STATE and event.state in TERMINAL:
                return
        if events:
            continue
        if state is None or state in TERMINAL:
            return  # finished before this stream's cursor: nothing more will come
        if await request.is_disconnected():
            return
        if time.monotonic() - last_sent >= KEEPALIVE_S:
            last_sent = time.monotonic()
            yield ServerSentEvent(comment="keep-alive")
        await anyio.sleep(STREAM_POLL_S)
