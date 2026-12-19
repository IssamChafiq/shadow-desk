"""GET/PUT /settings: layering, validation, and live pick-up by the scheduler."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from shadowdesk.api.main import create_app
from shadowdesk.paper.scheduler import Scheduler
from shadowdesk.settings import ScheduleSettings


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(web_dist=None, worker="embedded"))


def test_get_defaults_report_sources(client: TestClient) -> None:
    body = client.get("/api/v1/settings").json()
    assert body["schedule"]["us_session_run_time"] == "23:15"
    assert body["sources"]["costs.commission_bps"] in ("default", "file")
    assert "existing paper account" in body["notes"][0]


def test_put_round_trip_marks_overrides(client: TestClient) -> None:
    put = client.put(
        "/api/v1/settings",
        json={"schedule": {"us_session_run_time": "22:45"}, "features": {"ai": True}},
    )
    assert put.status_code == 200
    got = client.get("/api/v1/settings").json()
    assert got["schedule"]["us_session_run_time"] == "22:45"
    assert got["features"]["ai"] is True
    assert got["sources"]["schedule.us_session_run_time"] == "override"
    assert got["sources"]["costs.commission_bps"] != "override"


def test_invalid_time_is_a_422_problem(client: TestClient) -> None:
    response = client.put("/api/v1/settings", json={"schedule": {"us_session_run_time": "25:99"}})
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert client.get("/api/v1/settings").json()["schedule"]["us_session_run_time"] == "23:15"


def test_unknown_timezone_is_rejected(client: TestClient) -> None:
    response = client.put("/api/v1/settings", json={"schedule": {"timezone": "Mars/Base"}})
    assert response.status_code == 422


def test_scheduler_follows_new_time_without_restart(client: TestClient) -> None:
    services = client.app.state.services  # type: ignore[attr-defined]
    scheduler = Scheduler(
        queue=services.queue, paper=services.paper, schedule=services.settings.schedule
    )
    assert scheduler.schedule.us_session_run_time == "23:15"
    client.put("/api/v1/settings", json={"schedule": {"us_session_run_time": "10:05"}})
    assert scheduler.schedule == ScheduleSettings(us_session_run_time="10:05")
    assert isinstance(scheduler.schedule.us_session_run_time, str)
    assert dt.time.fromisoformat(scheduler.schedule.us_session_run_time) == dt.time(10, 5)
