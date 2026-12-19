"""The paper scheduler: due times across daylight saving, dedupe, catch-up."""

from __future__ import annotations

import datetime as dt

import pytest

from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.db.engine import Database
from shadowdesk.jobs.models import JobState, Lane
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.paper.scheduler import (
    MAX_ATTEMPTS,
    PAPER_SESSION,
    RETRY_AFTER,
    Scheduler,
    due_session,
    retry_policy,
    run_time_for,
)
from shadowdesk.paper.store import PaperStore
from shadowdesk.settings import ScheduleSettings

D = dt.date
SCHEDULE = ScheduleSettings()


def utc(*args: int) -> dt.datetime:
    return dt.datetime(*args, tzinfo=dt.UTC)  # type: ignore[misc]


def test_run_times_follow_the_market() -> None:
    assert run_time_for("XNYS", SCHEDULE) == dt.time(23, 15)
    assert run_time_for("XNAS", SCHEDULE) == dt.time(23, 15)
    assert run_time_for("XPAR", SCHEDULE) == dt.time(18, 30)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # Winter (CET, UTC+1): 23:15 Paris is 22:15 UTC. Wed 2024-03-06.
        (utc(2024, 3, 6, 22, 14), D(2024, 3, 5)),
        (utc(2024, 3, 6, 22, 15), D(2024, 3, 6)),
        # US clocks changed on 03-10, EU not yet: the Paris time stays 23:15 local (22:15 UTC).
        (utc(2024, 3, 12, 22, 14), D(2024, 3, 11)),
        (utc(2024, 3, 12, 22, 15), D(2024, 3, 12)),
        # EU clocks changed on 03-31 (CEST, UTC+2): 23:15 Paris is now 21:15 UTC.
        (utc(2024, 4, 2, 21, 14), D(2024, 4, 1)),
        (utc(2024, 4, 2, 21, 15), D(2024, 4, 2)),
        # Friday night to Monday morning: still Friday's session.
        (utc(2024, 4, 6, 12, 0), D(2024, 4, 5)),
        (utc(2024, 4, 8, 12, 0), D(2024, 4, 5)),
    ],
)
def test_us_due_session_across_daylight_saving(now: dt.datetime, expected: dt.date) -> None:
    assert due_session("XNYS", now, SCHEDULE) == expected


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (utc(2024, 3, 28, 17, 29), D(2024, 3, 27)),
        (utc(2024, 3, 28, 17, 30), D(2024, 3, 28)),
        # Easter Monday (04-01) is closed on Euronext; 03-29 is Good Friday, closed too.
        (utc(2024, 4, 1, 16, 30), D(2024, 3, 28)),
        # After the change to CEST the same wall time is an hour earlier in UTC.
        (utc(2024, 4, 2, 16, 29), D(2024, 3, 28)),
        (utc(2024, 4, 2, 16, 30), D(2024, 4, 2)),
    ],
)
def test_euronext_due_session_across_daylight_saving(now: dt.datetime, expected: dt.date) -> None:
    assert due_session("XPAR", now, SCHEDULE) == expected


def test_due_session_rejects_naive_time() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        due_session("XNYS", dt.datetime(2024, 3, 6, 23, 15), SCHEDULE)  # noqa: DTZ001


def test_retry_policy_gives_up_on_the_fourth_attempt() -> None:
    now = utc(2024, 3, 6, 22, 0)
    assert [retry_policy(n, now) for n in (1, 2, 3)] == [now + RETRY_AFTER] * 3
    assert retry_policy(MAX_ATTEMPTS, now) is None


def _account(store: PaperStore, calendar: str = "XNYS", symbol: str = "FAKEA") -> str:
    config = RunConfig.model_validate(
        {
            "strategy": "buy_and_hold",
            "symbols": [symbol],
            "start": D(2024, 1, 2),
            "end": D(2024, 6, 28),
            "price_basis": PriceBasis.RAW_WITH_ACTIONS,
        }
    )
    return store.create_account(name="A", config=config, calendar=calendar).id


def test_no_accounts_nothing_queued(db: Database, store: PaperStore) -> None:
    scheduler = Scheduler(queue=JobQueue(db), paper=store, schedule=SCHEDULE)
    assert scheduler.tick(utc(2024, 3, 6, 23, 0)) == []


def test_two_schedulers_never_double_enqueue(db: Database, store: PaperStore) -> None:
    _account(store)
    queue = JobQueue(db)
    embedded = Scheduler(queue=queue, paper=store, schedule=SCHEDULE)
    external = Scheduler(queue=JobQueue(db), paper=store, schedule=SCHEDULE)
    now = utc(2024, 3, 6, 22, 30)
    first = embedded.tick(now)
    second = external.tick(now)
    assert len(first) == 1 and first[0].key == "session:XNYS:2024-03-06"
    assert second == [] and embedded.tick(now) == []
    jobs = queue.recent(kind=PAPER_SESSION)
    assert len(jobs) == 1


def test_before_the_run_time_the_previous_session_is_queued_once(
    db: Database, store: PaperStore
) -> None:
    """The first tick after downtime queues the last missed session; later ticks add nothing."""
    _account(store)
    scheduler = Scheduler(queue=JobQueue(db), paper=store, schedule=SCHEDULE)
    queued = scheduler.tick(utc(2024, 3, 6, 12, 0))
    assert [q.key for q in queued] == ["session:XNYS:2024-03-05"]
    assert scheduler.tick(utc(2024, 3, 6, 12, 5)) == []
    assert [q.key for q in scheduler.tick(utc(2024, 3, 6, 22, 15))] == ["session:XNYS:2024-03-06"]


def test_each_calendar_gets_its_own_session(db: Database, store: PaperStore) -> None:
    config = RunConfig.model_validate(
        {
            "strategy": "buy_and_hold",
            "symbols": ["MC.PA"],
            "start": D(2024, 1, 2),
            "end": D(2024, 6, 28),
            "price_basis": PriceBasis.RAW_WITH_ACTIONS,
        }
    )
    _account(store)
    store.create_account(name="EU", config=config, calendar="XPAR")
    scheduler = Scheduler(queue=JobQueue(db), paper=store, schedule=SCHEDULE)
    keys = {q.key for q in scheduler.tick(utc(2024, 3, 6, 22, 30))}
    assert keys == {"session:XNYS:2024-03-06", "session:XPAR:2024-03-06"}


def test_catch_up_for_an_account_added_after_the_session_was_queued(
    db: Database, store: PaperStore
) -> None:
    queue = JobQueue(db)
    now = utc(2024, 3, 6, 22, 30)
    _account(store)
    Scheduler(queue=queue, paper=store, schedule=SCHEDULE).tick(now)
    (job,) = queue.recent(kind=PAPER_SESSION)
    claimed = queue.claim(Lane.DATA, "w")
    assert claimed is not None and claimed.id == job.id
    queue.finish(job.id, JobState.SUCCEEDED, "Done")
    late = _account(store)
    restarted = Scheduler(queue=queue, paper=store, schedule=SCHEDULE)
    queued = restarted.tick(now)
    assert [q.key.split(":")[0] for q in queued] == ["catchup"]
    assert late in queued[0].key
    # Later ticks of the same worker do not repeat the catch-up.
    assert restarted.tick(now) == []
