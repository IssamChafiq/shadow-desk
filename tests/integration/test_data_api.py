"""Data, universe and job endpoints end to end, with an offline fake provider."""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from shadowdesk.api.main import create_app

D = dt.date
API = "/api/v1"


@pytest.fixture
def provider() -> FakeProvider:
    bars = make_bars(D(2010, 1, 4), D(2024, 3, 28))
    return FakeProvider(
        bars={"FAKEA": bars, "FAKEB": make_bars(D(2015, 1, 2), D(2024, 3, 28), base=40)},
        actions={"FAKEA": make_actions([(D(2020, 6, 15), "dividend", 0.5)])},
    )


@pytest.fixture
def clock() -> Clock:
    return Clock(utc(2024, 3, 15, 22))


@pytest.fixture
def client(provider: FakeProvider, clock: Clock) -> Iterator[TestClient]:
    app = create_app(web_dist=None, providers=lambda: [provider], clock=clock)
    with TestClient(app) as c:
        yield c


def wait_for_job(client: TestClient, job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        job: dict[str, Any] = client.get(f"{API}/jobs/{job_id}").json()
        if job["state"] in {"succeeded", "failed", "cancelled"}:
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def create_test_universe(client: TestClient) -> None:
    r = client.post(
        f"{API}/universes",
        json={"name": "synthetic_test", "kind": "etf", "symbols": ["FAKEA", "FAKEB"]},
    )
    assert r.status_code == 201, r.text


def test_universes_list_and_get(client: TestClient) -> None:
    names = {u["name"] for u in client.get(f"{API}/universes").json()}
    assert {"core_etf_us", "sectors_us", "pairs_candidates", "megacap_us"} <= names
    mega = client.get(f"{API}/universes/megacap_us").json()
    assert mega["survivorship_warning"] and mega["versions"] == [1]
    assert client.get(f"{API}/universes/nope").status_code == 404


def test_create_universe_validation_and_conflict(client: TestClient) -> None:
    bad = client.post(f"{API}/universes", json={"name": "x y", "kind": "etf", "symbols": ["../a"]})
    assert bad.status_code == 422
    body = bad.json()
    assert bad.headers["content-type"].startswith("application/problem+json")
    assert {tuple(e["loc"][-1:]) for e in body["errors"]} >= {("name",), ("symbols",)}
    create_test_universe(client)
    again = client.post(
        f"{API}/universes",
        json={"name": "synthetic_test", "kind": "etf", "symbols": ["FAKEA", "FAKEB"]},
    )
    assert again.status_code == 409


def test_refresh_universe_then_coverage_bars_quality(client: TestClient) -> None:
    create_test_universe(client)
    before = client.get(f"{API}/data/symbols", params={"universe": "synthetic_test"}).json()
    assert [i["provider"] for i in before["items"]] == [None, None]

    accepted = client.post(f"{API}/data/refresh", json={"universe": "synthetic_test"})
    assert accepted.status_code == 202
    job = wait_for_job(client, accepted.json()["job_id"])
    assert job["state"] == "succeeded", job
    assert job["progress"] == 1.0
    assert job["result"]["failed"] == []
    assert any("FAKEA:" in e["message"] for e in job["events"])

    cov = client.get(f"{API}/data/symbols", params={"universe": "synthetic_test"}).json()
    assert cov["universe"] == {"name": "synthetic_test", "version": 1}
    assert cov["latest_session"] == "2024-03-15"
    a = cov["items"][0]
    assert a["symbol"] == "FAKEA" and a["first_date"] == "2010-01-04"
    assert a["last_date"] == "2024-03-15" and a["years"] >= 10 and a["up_to_date"]
    assert a["quality"] == "ok" and len(a["content_hash"]) == 64

    health = client.get(f"{API}/health").json()
    assert health["latest_session"] == "2024-03-15"

    raw = client.get(
        f"{API}/data/symbols/FAKEA/bars",
        params={"start": "2020-06-10", "end": "2020-06-20", "basis": "raw_with_actions"},
    ).json()
    adj = client.get(
        f"{API}/data/symbols/fakea/bars", params={"start": "2020-06-10", "end": "2020-06-20"}
    ).json()
    assert raw["actions"] == [{"ex_date": "2020-06-15", "type": "dividend", "value": 0.5}]
    assert adj["basis"] == "adjusted" and adj["notes"] == []
    assert adj["bars"][0]["close"] < raw["bars"][0]["close"]
    assert adj["bars"][-1]["close"] == raw["bars"][-1]["close"]

    quality = client.get(f"{API}/data/quality").json()
    assert quality["counts"] == {"ok": 2, "warn": 0, "error": 0}
    detail = client.get(f"{API}/data/quality/FAKEB").json()
    assert detail["symbol"] == "FAKEB" and len(detail["checks"]) == 12


def test_incremental_refresh_of_symbols(
    client: TestClient, provider: FakeProvider, clock: Clock
) -> None:
    job = wait_for_job(
        client, client.post(f"{API}/data/refresh", json={"symbols": ["fakea"]}).json()["job_id"]
    )
    assert job["state"] == "succeeded"
    clock.now = utc(2024, 3, 19, 22)
    job = wait_for_job(
        client, client.post(f"{API}/data/refresh", json={"symbols": ["FAKEA"]}).json()["job_id"]
    )
    outcome = job["result"]["outcomes"][0]
    assert outcome["new_bars"] == 2 and outcome["full"] is False
    assert provider.bar_calls()[-1][1] > D(2024, 1, 1)  # only the recent window was fetched


def test_failed_symbol_is_reported_in_the_job(client: TestClient) -> None:
    job = wait_for_job(
        client, client.post(f"{API}/data/refresh", json={"symbols": ["FAKEZ"]}).json()["job_id"]
    )
    assert job["state"] == "succeeded"
    assert job["result"]["failed"] == ["FAKEZ"]
    assert any(e["level"] == "error" for e in job["events"])


def test_refresh_request_validation(client: TestClient) -> None:
    assert client.post(f"{API}/data/refresh", json={}).status_code == 422
    assert (
        client.post(
            f"{API}/data/refresh", json={"universe": "core_etf_us", "symbols": ["SPY"]}
        ).status_code
        == 422
    )
    assert client.post(f"{API}/data/refresh", json={"universe": "nope"}).status_code == 404


def test_not_found_and_bad_input(client: TestClient) -> None:
    assert client.get(f"{API}/data/symbols/FAKEA/bars").status_code == 404
    assert client.get(f"{API}/data/symbols/..%2Fx/bars").status_code in {404, 422}
    assert client.get(f"{API}/data/symbols/bad sym/bars").status_code == 422
    assert (
        client.get(
            f"{API}/data/symbols/FAKEA/bars", params={"start": "2024-02-01", "end": "2024-01-01"}
        ).status_code
        == 422
    )
    assert (
        client.get(f"{API}/data/symbols/FAKEA/bars", params={"basis": "magic"}).status_code == 422
    )
    assert client.get(f"{API}/data/quality/FAKEA").status_code == 404
    assert client.get(f"{API}/data/symbols", params={"universe": "nope"}).status_code == 404
    assert client.get(f"{API}/jobs/unknown").status_code == 404
    assert client.post(f"{API}/jobs/unknown/cancel").status_code == 404
    assert client.get(f"{API}/data/symbols").json()["items"] == []
    assert client.get(f"{API}/jobs").json() == []
