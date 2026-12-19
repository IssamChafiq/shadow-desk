"""The paper_session job: handler end to end, retries, one session per account at a time."""

from __future__ import annotations

import datetime as dt
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import polars as pl
import pytest

from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.jobs import handlers
from shadowdesk.jobs.context import JobContext
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.models import JobState, Lane
from shadowdesk.paper import store as paper_store
from shadowdesk.paper.models import PaperAccount, SessionStatus
from shadowdesk.paper.scheduler import MAX_ATTEMPTS, PAPER_SESSION, RETRY_AFTER, Scheduler
from shadowdesk.services import Services, build_services
from shadowdesk.settings import get_settings

D = dt.date
LAST = D(2024, 3, 28)
# 23:30 in Paris (CET): after the 23:15 run time, so the 03-28 session is due.
NOW = utc(2024, 3, 28, 22, 30)


@dataclass
class Rig:
    services: Services
    clock: Clock
    scheduler: Scheduler
    provider: FakeProvider


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    start = D(2023, 6, 1)
    provider = FakeProvider(
        bars={
            "FAKEA": make_bars(start, LAST, base=50),
            "FAKEB": make_bars(start, LAST, base=80, drift=-0.0004),
        },
        actions={"FAKEA": make_actions([(D(2024, 3, 20), "dividend", 0.4)])},
    )
    clock = Clock(NOW)
    settings = get_settings()
    services = build_services(settings, providers=lambda: [provider], clock=clock)
    monkeypatch.setattr(paper_store, "_now", lambda: clock())
    services.data.ingestor().refresh_many(["FAKEA", "FAKEB"])
    scheduler = Scheduler(queue=services.queue, paper=services.paper, schedule=settings.schedule)
    yield Rig(services, clock, scheduler, provider)
    services.close()


def _account(rig: Rig, start: dt.date | None = None) -> PaperAccount:
    config = RunConfig.model_validate(
        {
            "strategy": "sma_cross",
            "params": {"fast": 3, "slow": 8},
            "symbols": ["FAKEA", "FAKEB"],
            "start": start or D(2024, 3, 26),
            "end": LAST,
            "price_basis": PriceBasis.RAW_WITH_ACTIONS,
            "benchmark": None,
        }
    )
    return rig.services.paper.create_account(name="Trend", config=config)


def _run_next(rig: Rig) -> tuple[str, JobState]:
    job = rig.services.queue.claim(Lane.DATA, "test-worker")
    assert job is not None and job.kind == PAPER_SESSION
    return job.id, execute_job(rig.services, job.id, job.kind, job.payload)


def test_scheduled_job_runs_the_pipeline_and_notifies(rig: Rig) -> None:
    account = _account(rig)
    queued = rig.scheduler.tick(rig.clock())
    assert [q.key for q in queued] == ["session:XNYS:2024-03-28"]
    job_id, state = _run_next(rig)
    assert state is JobState.SUCCEEDED

    entries = rig.services.paper.entries_between(account.id, D(2024, 3, 26), LAST)
    assert [e.session_date for e in entries] == [D(2024, 3, 26), D(2024, 3, 27), D(2024, 3, 28)]
    record = rig.services.queue.get(job_id)
    assert record is not None and record.result is not None
    assert [r["status"] for r in record.result["accounts"][account.id]] == ["done"] * 3
    # on_result ran for each session: an in-app notification per finished day.
    titles = [n.title for n in rig.services.notifier.notifications.recent()]
    assert sum("done" in t for t in titles) == 3

    # Nothing left to do: the same tick queues nothing and a re-run is a no-op.
    assert rig.scheduler.tick(rig.clock()) == []


def test_retries_every_half_hour_then_fails_visibly(rig: Rig) -> None:
    account = _account(rig)
    store = rig.services.data.store
    full = store.read_raw_bars("FAKEB", "fakeprov")
    early = full.filter(pl.col("session_date") < LAST)
    store.write_bars("fakeprov", "FAKEB", early)
    rig.provider.bars["FAKEB"] = early  # the provider has not published the day yet

    rig.scheduler.tick(rig.clock())
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _run_next(rig)
        record = rig.services.paper.get_session(account.id, LAST)
        assert record is not None and record.attempts == attempt
        if attempt < MAX_ATTEMPTS:
            assert record.status is SessionStatus.WAITING_FOR_DATA
            assert record.next_retry_at == rig.clock() + RETRY_AFTER
            rig.clock.now += RETRY_AFTER - dt.timedelta(minutes=1)
            assert rig.scheduler.tick(rig.clock()) == []  # not due yet
            rig.clock.now += dt.timedelta(minutes=1)
            queued = rig.scheduler.tick(rig.clock())
            assert [q.key.split(":")[0] for q in queued] == ["retry"]

    assert record.status is SessionStatus.FAILED
    assert record.reason is not None and "gave up after 4 attempts" in record.reason
    assert "FAKEB" in record.reason
    assert rig.scheduler.tick(rig.clock()) == []
    assert rig.services.queue.claim(Lane.DATA, "w") is None
    titles = [n.title for n in rig.services.notifier.notifications.recent()]
    assert any("waiting for data" in t for t in titles)
    assert any("session failed" in t for t in titles)


def test_recompute_job_appends_a_revision(rig: Rig) -> None:
    account = _account(rig)
    rig.services.paper_sessions.run_until(account.id)
    job = rig.services.queue.submit(
        PAPER_SESSION,
        "recompute",
        {"mode": "recompute", "accounts": [account.id], "date": "2024-03-27"},
        Lane.DATA,
    )
    claimed = rig.services.queue.claim(Lane.DATA, "w")
    assert claimed is not None and claimed.id == job.id
    assert execute_job(rig.services, job.id, claimed.kind, claimed.payload) is JobState.SUCCEEDED
    latest = rig.services.paper.latest_entry(account.id, D(2024, 3, 27))
    assert latest is not None and latest.revision == 2


def test_one_session_per_account_at_a_time(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    account = _account(rig)
    active = [0]
    peak = [0]
    lock = threading.Lock()
    real = rig.services.paper_sessions.run_until

    def slow_run_until(*args: Any, **kwargs: Any) -> Any:
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.2)
        try:
            return real(*args, **kwargs)
        finally:
            with lock:
                active[0] -= 1

    monkeypatch.setattr(rig.services.paper_sessions, "run_until", slow_run_until)
    payload = {"mode": "run_today", "accounts": [account.id], "date": LAST.isoformat()}
    errors: list[BaseException] = []

    def work() -> None:
        job = rig.services.queue.submit(PAPER_SESSION, "t", payload, Lane.DATA)
        try:
            handlers.HANDLERS[PAPER_SESSION](
                rig.services, payload, JobContext(rig.services.queue, job.id)
            )
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert errors == []
    assert peak[0] == 1
    assert len(rig.services.paper.entries_between(account.id, D(2024, 3, 26), LAST)) == 3
