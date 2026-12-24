"""The job system with a real ``shadowdesk worker`` process.

Five backtests submitted at once run in parallel in worker child processes,
stream live progress through the API, and get distinct trial numbers; a
queued job can be cancelled; killing the worker mid-run fails that job as
interrupted while the queued one runs on the next worker.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from _support.api import API, wait_for_job
from _support.market import Clock, FakeProvider, make_bars, utc
from _support.sse import read_sse
from shadowdesk.api.main import create_app
from shadowdesk.db.engine import Database
from shadowdesk.jobs.queue import INTERRUPTED
from shadowdesk.services import build_data_service
from shadowdesk.settings import get_settings

D = dt.date
SYMBOLS = [f"FAKE{i:02d}" for i in range(20)]
PERIOD = {"start": "1996-01-02", "end": "2024-03-28"}


def _ingest() -> None:
    provider = FakeProvider(
        bars={
            s: make_bars(D(1995, 1, 3), D(2024, 3, 28), base=20 + i, drift=0.0002 + i * 0.00002)
            for i, s in enumerate(SYMBOLS)
        }
    )
    service = build_data_service(
        get_settings(), providers=lambda: [provider], clock=Clock(utc(2024, 3, 29, 22))
    )
    outcomes = service.ingestor().refresh_many(SYMBOLS, full=False)
    assert all(o.error is None for o in outcomes), outcomes


class WorkerProcess:
    def __init__(self, log: Path, processes: int) -> None:
        env = os.environ | {
            "SHADOWDESK_WORKER__PROCESSES": str(processes),
            "SHADOWDESK_WORKER__HEARTBEAT_S": "0.5",
            "SHADOWDESK_WORKER__STALE_AFTER_S": "3",
        }
        self.log = log.open("ab")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "shadowdesk.cli", "worker"],
            env=env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(30)
        self.log.close()


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    _ingest()
    with TestClient(create_app(web_dist=None)) as client:  # jobs go to the external worker
        yield client


def _submit(client: TestClient, **params: Any) -> str:
    body = {"strategy": "sma_cross", "symbols": SYMBOLS, "benchmark": None, "params": params}
    r = client.post(f"{API}/runs", json=body | PERIOD)
    assert r.status_code == 202, r.text
    return str(r.json()["job_id"])


def _when(job: dict[str, Any], key: str) -> dt.datetime:
    return dt.datetime.fromisoformat(job[key])


def test_five_concurrent_runs_with_live_progress_and_cancel(
    api: TestClient, tmp_path: Path
) -> None:
    worker = WorkerProcess(tmp_path / "worker.log", processes=3)
    try:
        jobs = [_submit(api, fast=10 + 5 * i, slow=100 + 20 * i) for i in range(5)]
        extra = _submit(api)
        cancelled = api.post(f"{API}/jobs/{extra}/cancel").json()
        assert cancelled["state"] in {"cancelled", "running"}

        stream = read_sse(api, f"{API}/jobs/{jobs[0]}/events")  # live, until it ends
        types = [e.event for e in stream]
        assert types[0] == "state" and types[-1] == "state" and "progress" in types
        assert stream[-1].data["state"] == "succeeded"

        done = [wait_for_job(api, j, timeout=180) for j in jobs]
        assert [j["state"] for j in done] == ["succeeded"] * 5, done
        assert wait_for_job(api, extra, timeout=60)["state"] == "cancelled"

        # They ran in parallel: at some moment three were running at once.
        moments = sorted(_when(j, "started_at") for j in done)
        overlap = max(
            sum(_when(j, "started_at") <= t < _when(j, "finished_at") for j in done)
            for t in moments
        )
        assert overlap == 3

        trials = sorted(
            api.get(f"{API}/runs/{j['result']['run_id']}").json()["assumptions"]["trial_count"]
            for j in done
        )
        assert trials == [1, 2, 3, 4, 5]
        registry = Database(get_settings().paths.db_path)
        with registry.read() as conn:
            rows = conn.exec_driver_sql("SELECT source, source_id FROM trials").all()
        registry.dispose()
        assert sorted(tuple(r) for r in rows) == sorted(
            ("run", j["result"]["run_id"]) for j in done
        )
        assert api.get(f"{API}/health").json()["worker_online"] is True
    finally:
        worker.kill()


def test_killed_worker_fails_its_job_and_the_next_worker_continues(
    api: TestClient, tmp_path: Path
) -> None:
    log = tmp_path / "worker.log"
    first = WorkerProcess(log, processes=1)
    try:
        running = _submit(api)
        waiting = _submit(api, fast=20, slow=100)
        deadline = time.monotonic() + 120
        while True:  # kill it mid-simulation
            job = api.get(f"{API}/jobs/{running}").json()
            if any(e["type"] == "progress" for e in job["events"]):
                break
            assert job["state"] in {"queued", "running"}, job
            assert time.monotonic() < deadline, log.read_text(errors="replace")
            time.sleep(0.05)
        first.kill()
    finally:
        first.kill()

    second = WorkerProcess(log, processes=1)
    try:
        failed = wait_for_job(api, running, timeout=60)
        assert failed["state"] == "failed" and failed["error"] == INTERRUPTED
        assert wait_for_job(api, waiting, timeout=120)["state"] == "succeeded"
    finally:
        second.kill()
