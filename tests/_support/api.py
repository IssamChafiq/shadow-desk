"""Helpers for API tests."""

from __future__ import annotations

import time
from typing import Any

from fastapi.testclient import TestClient

API = "/api/v1"

VAULT_START, VAULT_END = "1990-01-01", "1990-12-31"
"""A vault period in the past, so test data never falls into the locked hold-out."""
VAULT_ENV = {"SHADOWDESK_VAULT__START": VAULT_START, "SHADOWDESK_VAULT__END": VAULT_END}


def wait_for_job(client: TestClient, job_id: str, timeout: float = 30) -> dict[str, Any]:
    """Poll ``GET /jobs/{id}`` until the job reaches a final state."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job: dict[str, Any] = client.get(f"{API}/jobs/{job_id}").json()
        if job["state"] in {"succeeded", "failed", "cancelled"}:
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")
