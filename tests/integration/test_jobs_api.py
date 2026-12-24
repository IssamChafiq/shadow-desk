"""Jobs over HTTP: listing, cancel, live progress over SSE, health of the worker."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.sse import read_sse
from shadowdesk.api.main import create_app
from shadowdesk.jobs import handlers
from shadowdesk.jobs.context import JobContext
from shadowdesk.jobs.models import Lane
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.services import Services

release = threading.Event()


def _steps(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    for i in range(3):
        ctx.report(f"step {i + 1}", progress=(i + 1) / 4)
    if payload.get("hold"):
        while not release.is_set():
            ctx.raise_if_cancelled()
            time.sleep(0.01)
    return {"steps": 3}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    release.clear()
    monkeypatch.setitem(handlers.HANDLERS, "steps", _steps)
    with TestClient(create_app(web_dist=None, worker="embedded")) as c:
        yield c
    release.set()


def _queue(client: TestClient) -> JobQueue:
    queue: JobQueue = client.app.state.job_queue  # type: ignore[attr-defined]
    return queue


def test_stream_replays_and_ends_on_the_final_state(client: TestClient) -> None:
    job = _queue(client).submit("steps", "Three steps", {}, Lane.COMPUTE)
    events = read_sse(client, f"{API}/jobs/{job.id}/events")

    assert [e.event for e in events] == ["state", "state", "log", "log", "log", "state"]
    assert [e.data["message"] for e in events] == [
        "Queued",
        "Started",
        "step 1",
        "step 2",
        "step 3",
        "Done",
    ]
    assert events[-1].data["state"] == "succeeded"
    ids = [int(e.id or 0) for e in events]
    assert ids == sorted(ids) and [e.data["id"] for e in events] == ids

    # A browser reconnecting with Last-Event-ID gets only what it missed.
    resumed = read_sse(
        client, f"{API}/jobs/{job.id}/events", headers={"Last-Event-ID": str(ids[3])}
    )
    assert [e.data["message"] for e in resumed] == ["step 3", "Done"]
    # After the end, nothing is left to send: the stream closes at once.
    assert read_sse(client, f"{API}/jobs/{job.id}/events?after={ids[-1]}") == []


def test_stream_sends_the_final_state_of_a_job_that_ends_between_two_reads(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    queue = _queue(client)
    job = queue.submit("steps", "Held", {"hold": True}, Lane.COMPUTE)
    read_events = queue.events_since

    def finish_after_an_empty_read(job_id: str, after: int) -> Any:
        events = read_events(job_id, after)
        if not events and not release.is_set():
            release.set()
            wait_for_job(client, job_id)
        return events

    monkeypatch.setattr(queue, "events_since", finish_after_an_empty_read)
    events = read_sse(client, f"{API}/jobs/{job.id}/events")

    assert events[-1].data["message"] == "Done"
    assert events[-1].data["state"] == "succeeded"


def test_stream_follows_a_running_job_live(client: TestClient) -> None:
    job = _queue(client).submit("steps", "Held", {"hold": True}, Lane.COMPUTE)
    threading.Timer(0.5, release.set).start()
    events = read_sse(client, f"{API}/jobs/{job.id}/events")
    assert events[-1].data["state"] == "succeeded"
    assert "step 3" in [e.data["message"] for e in events]


def test_cancel_a_running_job_over_http(client: TestClient) -> None:
    job = _queue(client).submit("steps", "Held", {"hold": True}, Lane.COMPUTE)
    deadline = time.monotonic() + 10
    while client.get(f"{API}/jobs/{job.id}").json()["state"] != "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    asked = client.post(f"{API}/jobs/{job.id}/cancel").json()
    assert asked["cancel_requested"] is True
    done = wait_for_job(client, job.id)
    assert done["state"] == "cancelled" and done["events"][-1]["message"] == "Cancelled"


def test_listing_filters_unknown_jobs_and_health(client: TestClient) -> None:
    first = _queue(client).submit("steps", "A", {}, Lane.COMPUTE)
    wait_for_job(client, first.id)
    listed = client.get(f"{API}/jobs", params={"state": ["succeeded"], "kind": "steps"}).json()
    assert [j["id"] for j in listed] == [first.id] and listed[0]["events"] == []
    assert client.get(f"{API}/jobs", params={"state": ["failed"]}).json() == []

    for path in ("", "/events"):
        r = client.get(f"{API}/jobs/nope{path}")
        assert r.status_code == 404
        assert r.headers["content-type"].startswith("application/problem+json")
    assert client.post(f"{API}/jobs/nope/cancel").status_code == 404

    health = client.get(f"{API}/health").json()
    assert health["worker_online"] is True
    assert health["queued_jobs"] == health["running_jobs"] == 0


def test_without_a_worker_jobs_wait_and_health_says_so() -> None:
    with TestClient(create_app(web_dist=None)) as c:  # external worker, none running
        health = c.get(f"{API}/health").json()
        assert health["worker_online"] is False
        job = c.app.state.job_queue.submit("steps", "A", {}, Lane.COMPUTE)  # type: ignore[attr-defined]
        time.sleep(0.3)
        assert c.get(f"{API}/jobs/{job.id}").json()["state"] == "queued"
        assert c.get(f"{API}/health").json()["queued_jobs"] == 1
