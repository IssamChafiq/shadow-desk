"""When paper sessions run: the daily schedule, startup catch-up and data retries.

The scheduler lives in the worker. Each tick it looks at the exchange calendars
that have active accounts and queues a ``paper_session`` job for the latest
session whose run time has passed (23:15 Paris for US markets, 18:30 for
Euronext, both configurable). Run times are wall-clock times in the schedule's
time zone, so they follow daylight saving: 23:15 in Paris is 17:15 or 18:15 in
New York, always after the 16:00 close, and the US and EU clocks change on
different dates.

Every job carries a unique key and :meth:`JobQueue.submit_once` takes it
atomically, so a worker embedded in the API and a separate ``shadowdesk worker``
never queue the same session twice. A session that waits for data is retried
every 30 minutes; after four attempts it is marked failed, with the reason.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from shadowdesk.data.calendars import is_session
from shadowdesk.jobs.models import TERMINAL, Lane
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.log import get_logger
from shadowdesk.paper.models import AccountState, PaperAccount, SessionStatus
from shadowdesk.paper.store import PaperStore
from shadowdesk.settings import ScheduleSettings

log = get_logger(__name__)

PAPER_SESSION = "paper_session"
RETRY_AFTER = dt.timedelta(minutes=30)
MAX_ATTEMPTS = 4
"""Attempts (the first run included) before a session that lacks data is marked failed."""
_LOOKBACK_DAYS = 10


def run_time_for(calendar: str, schedule: ScheduleSettings) -> dt.time:
    """The configured wall-clock run time for a calendar."""
    text = (
        schedule.euronext_session_run_time if calendar == "XPAR" else schedule.us_session_run_time
    )
    hour, minute = text.split(":")
    return dt.time(int(hour), int(minute))


def due_session(calendar: str, now: dt.datetime, schedule: ScheduleSettings) -> dt.date | None:
    """The latest session whose run time (in the schedule's time zone) is at or before ``now``.

    The local date is searched backwards, so before tonight's run time this
    returns the previous session, and over a weekend or holiday the last open day.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    zone = ZoneInfo(schedule.timezone)
    at = run_time_for(calendar, schedule)
    today = now.astimezone(zone).date()
    for back in range(_LOOKBACK_DAYS):
        day = today - dt.timedelta(days=back)
        if not is_session(calendar, day):
            continue
        if dt.datetime.combine(day, at, tzinfo=zone) <= now:
            return day
    return None


@dataclass(frozen=True, slots=True)
class Enqueued:
    job_id: str
    key: str


class Scheduler:
    def __init__(
        self,
        *,
        queue: JobQueue,
        paper: PaperStore,
        schedule: ScheduleSettings | Callable[[], ScheduleSettings],
    ) -> None:
        self.queue = queue
        self.paper = paper
        self._schedule = schedule
        self._started = False

    @property
    def schedule(self) -> ScheduleSettings:
        """The schedule now in force (a callable source is re-read, so edits apply live)."""
        source = self._schedule
        return source() if callable(source) else source

    def tick(self, now: dt.datetime) -> list[Enqueued]:
        """Queue what is due at ``now``; safe to call as often as you like."""
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        first = not self._started
        self._started = True
        accounts = [a for a in self.paper.list_accounts() if a.state is AccountState.ACTIVE]
        calendars = sorted({a.calendar for a in accounts})
        out: list[Enqueued] = []
        for calendar in calendars:
            day = due_session(calendar, now, self.schedule)
            if day is None:
                continue
            key = f"session:{calendar}:{day.isoformat()}"
            payload: dict[str, Any] = {
                "mode": "run_today",
                "calendar": calendar,
                "date": day.isoformat(),
            }
            queued = self._enqueue(f"Paper session {calendar} {day}", payload, key)
            out += queued
            state = self.queue.state_of_key(PAPER_SESSION, key)
            if first and not queued and state in TERMINAL:
                # That session already ran (maybe on another worker, maybe long ago).
                # Accounts created or left behind since then still need to replay up to it.
                behind = sorted(
                    a.id for a in accounts if a.calendar == calendar and self._behind(a, day)
                )
                if behind:
                    stamp = now.strftime("%Y%m%dT%H")
                    payload = {
                        "mode": "run_today",
                        "calendar": calendar,
                        "date": day.isoformat(),
                        "accounts": behind,
                    }
                    key = f"catchup:{calendar}:{day.isoformat()}:{','.join(behind)}:{stamp}"
                    out += self._enqueue(f"Paper catch-up {calendar} {day}", payload, key)
        out += self._retries(now)
        return out

    def _behind(self, account: PaperAccount, day: dt.date) -> bool:
        """True when the account has no entry for ``day`` (and ``day`` is not before inception)."""
        if day < account.inception_date:
            return False
        return self.paper.latest_entry(account.id, day) is None

    def _retries(self, now: dt.datetime) -> list[Enqueued]:
        """Re-queue sessions that wait for data once their retry time has come."""
        out: list[Enqueued] = []
        for account in self.paper.list_accounts():
            if account.state is not AccountState.ACTIVE:
                continue
            for record in self.paper.waiting_sessions(account.id):
                due = record.next_retry_at
                if record.status is not SessionStatus.WAITING_FOR_DATA or due is None or due > now:
                    continue
                day = record.session_date
                key = f"retry:{account.id}:{day.isoformat()}:{record.attempts}"
                payload = {
                    "mode": "run_today",
                    "accounts": [account.id],
                    "date": day.isoformat(),
                    "attempt": record.attempts + 1,
                }
                title = f"Paper retry {account.name} {day} (attempt {record.attempts + 1})"
                out += self._enqueue(title, payload, key)
        return out

    def _enqueue(self, title: str, payload: dict[str, Any], key: str) -> list[Enqueued]:
        job = self.queue.submit_once(PAPER_SESSION, title, payload, Lane.DATA, key)
        if job is None:
            return []
        log.info("paper_session_enqueued", job_id=job.id, key=key)
        return [Enqueued(job.id, key)]


def retry_policy(attempts: int, now: dt.datetime) -> dt.datetime | None:
    """When to look again after ``attempts`` tries found data missing; ``None`` means give up."""
    return None if attempts >= MAX_ATTEMPTS else now + RETRY_AFTER


__all__ = [
    "MAX_ATTEMPTS",
    "PAPER_SESSION",
    "RETRY_AFTER",
    "Enqueued",
    "Scheduler",
    "due_session",
    "retry_policy",
    "run_time_for",
]
