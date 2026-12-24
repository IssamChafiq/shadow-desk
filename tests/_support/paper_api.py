"""Shared constants and helpers of the paper API tests."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.market import Clock, FakeProvider
from shadowdesk.services import Services

D = dt.date
FIRST = D(2024, 3, 15)
LAST = D(2024, 3, 28)

CONFIG: dict[str, Any] = {
    "strategy": "sma_cross",
    "params": {"fast": 3, "slow": 8},
    "symbols": ["FAKEA", "FAKEB"],
    "start": "2024-01-02",
    "end": "2024-03-28",
    "price_basis": "raw_with_actions",
    "benchmark": None,
}


def promote(client: TestClient, **over: Any) -> dict[str, Any]:
    body = {
        "name": "Trend",
        "inception_date": FIRST.isoformat(),
        "initial_capital": 50_000,
        "config": CONFIG,
        **over,
    }
    r = client.post(f"{API}/paper-accounts", json=body)
    assert r.status_code == 201, r.text
    created: dict[str, Any] = r.json()
    return created


def promote_and_run(client: TestClient, **over: Any) -> dict[str, Any]:
    created = promote(client, **over)
    assert wait_for_job(client, created["job_id"])["state"] == "succeeded"
    return created


@dataclass
class StillPaper:
    """The paper app without a worker: nothing runs unless the test runs it."""

    client: TestClient
    services: Services
    provider: FakeProvider
    clock: Clock

    def ingest(self) -> None:
        self.services.data.ingestor().refresh_many(["FAKEA", "FAKEB"])
