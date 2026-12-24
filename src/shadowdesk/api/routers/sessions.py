"""Paper sessions: run today, recompute, and read what each account did on a day."""

from __future__ import annotations

import datetime as dt
import itertools
from typing import Any

from fastapi import APIRouter, HTTPException, status

from shadowdesk.api.deps import JobQueueDep, ServicesDep
from shadowdesk.api.paper_views import assumptions_of, dollars, entry_view
from shadowdesk.api.routers.paper import get_account
from shadowdesk.api.schemas.data import JobAccepted
from shadowdesk.api.schemas.paper import (
    AccountSession,
    AccountSessionDetail,
    BarChange,
    NotableEventOut,
    RecomputeRequest,
    RevisionDiff,
    SessionDay,
    SessionDetail,
    SessionRunRequest,
    SessionStatusOut,
    StreakOut,
    TodayAccount,
    TodayOut,
    TodayState,
)
from shadowdesk.data.calendars import last_completed_session, sessions_in_range
from shadowdesk.jobs.handlers import LANES
from shadowdesk.paper.models import (
    AccountState,
    JournalEntry,
    PaperAccount,
    SessionRecord,
    SessionStatus,
)
from shadowdesk.paper.scheduler import PAPER_SESSION
from shadowdesk.paper.session import STALE_AFTER_RECOMPUTE, missing_symbols
from shadowdesk.paper.store import canonical_hash
from shadowdesk.paper.summary import BAR_FIELDS, data_revision_diff, notable_events, streaks
from shadowdesk.services import Services

router = APIRouter(prefix="/sessions", tags=["sessions"])

_SECTIONS = ("fills", "orders", "positions", "equity", "metrics", "bars", "snapshot")


@router.post("/run-today", operation_id="runToday", status_code=status.HTTP_202_ACCEPTED)
def run_today(
    services: ServicesDep, jobs: JobQueueDep, body: SessionRunRequest | None = None
) -> JobAccepted:
    """Ingest the latest bars and bring the accounts up to the last completed session.

    Safe to repeat: sessions already journaled are skipped.
    """
    wanted = body.accounts if body else None
    for account_id in wanted or []:
        get_account(services, account_id)
    payload: dict[str, Any] = {"mode": "run_today"}
    if wanted is not None:
        payload["accounts"] = wanted
    job = jobs.submit(PAPER_SESSION, "Run today's paper session", payload, LANES[PAPER_SESSION])
    return JobAccepted(job_id=job.id, state=job.state)


@router.post("/recompute", operation_id="recomputeSession", status_code=status.HTTP_202_ACCEPTED)
def recompute(body: RecomputeRequest, services: ServicesDep, jobs: JobQueueDep) -> JobAccepted:
    """Replay one journaled day with today's data and append it as the next revision."""
    account = get_account(services, body.account_id)
    if account.state is not AccountState.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"account {account.id} is archived")
    if services.paper.latest_entry(account.id, body.date) is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"{body.date} has no journal entry to recompute"
        )
    payload = {"mode": "recompute", "accounts": [account.id], "date": body.date.isoformat()}
    job = jobs.submit(
        PAPER_SESSION,
        f"Recompute {account.name} {body.date}"[:200],
        payload,
        LANES[PAPER_SESSION],
    )
    return JobAccepted(job_id=job.id, state=job.state)


def _bar_changes(old: JournalEntry, new: JournalEntry) -> list[BarChange]:
    changes: list[BarChange] = []
    for symbol in sorted(set(old.bars) | set(new.bars)):
        before, after = old.bars.get(symbol, {}), new.bars.get(symbol, {})
        for name in BAR_FIELDS:
            if before.get(name) != after.get(name):
                changes.append(
                    BarChange(symbol=symbol, field=name, old=before.get(name), new=after.get(name))
                )
    return changes


def _diff(old: JournalEntry, new: JournalEntry) -> RevisionDiff:
    changed = [
        name
        for name in _SECTIONS
        if canonical_hash(getattr(old, name)) != canonical_hash(getattr(new, name))
    ]
    return RevisionDiff(
        from_revision=old.revision,
        to_revision=new.revision,
        equity_before=dollars(old.equity["equity_cents"]),
        equity_after=dollars(new.equity["equity_cents"]),
        changed=changed,
        bar_changes=_bar_changes(old, new),
    )


def _status_out(record: SessionRecord | None) -> SessionStatusOut | None:
    if record is None:
        return None
    return SessionStatusOut(
        status=record.status,
        reason=record.reason,
        attempts=record.attempts,
        next_retry_at=record.next_retry_at,
        stale=record.reason == STALE_AFTER_RECOMPUTE,
    )


def _account_session(services: Services, account: PaperAccount, day: dt.date) -> AccountSession:
    history = services.paper.entries_between(account.id, account.inception_date, day)
    current = history[-1] if history and history[-1].session_date == day else None
    record = services.paper.get_session(account.id, day)
    shown = streaks(history)
    events = notable_events(history, account.initial_capital_cents) if current is not None else []
    revisions = (
        len(services.paper.entries_between(account.id, day, day, all_revisions=True))
        if current is not None
        else 0
    )
    return AccountSession(
        account_id=account.id,
        name=account.name,
        colour=account.colour,
        assumptions=assumptions_of(services, account),
        status=_status_out(record),
        entry=entry_view(current) if current is not None else None,
        revisions=revisions,
        streaks=StreakOut(
            current_direction=shown.current_direction,
            current_length=shown.current_length,
            longest_up=shown.longest_up,
            longest_down=shown.longest_down,
        ),
        events=[
            NotableEventOut(
                kind=e.kind,
                session=e.session_date,
                title=e.title,
                detail=e.detail,
                symbol=e.symbol,
                value=e.value,
            )
            for e in events
        ],
    )


def _accounts_on(services: Services, day: dt.date) -> list[PaperAccount]:
    """Accounts that exist on ``day``: active ones, and archived ones with an entry that day."""
    out: list[PaperAccount] = []
    for account in services.paper.list_accounts(include_archived=True):
        if account.inception_date > day:
            continue
        if account.state is AccountState.ACTIVE or services.paper.latest_entry(account.id, day):
            out.append(account)
    return out


@router.get("", operation_id="listSessions")
def list_sessions(services: ServicesDep, date: dt.date | None = None) -> SessionDay:
    """Every account's state on ``date`` (default: the latest day any account has journaled)."""
    day = date
    if day is None:
        latest = [
            e.session_date
            for a in services.paper.list_accounts()
            for e in services.paper.entries_between(a.id, a.inception_date, dt.date.max)[-1:]
        ]
        day = max(latest, default=None)
    if day is None:
        return SessionDay(date=None, accounts=[])
    return SessionDay(
        date=day, accounts=[_account_session(services, a, day) for a in _accounts_on(services, day)]
    )


def _today_account(services: Services, account: PaperAccount, now: dt.datetime) -> TodayAccount:
    """Compare the account's journal with the sessions its calendar has completed by ``now``."""
    target = last_completed_session(account.calendar, now)
    history = services.paper.entries_between(account.id, account.inception_date, target)
    journaled = {entry.session_date for entry in history}
    started = target >= account.inception_date
    days = sessions_in_range(account.calendar, account.inception_date, target) if started else []
    blocking = next((day for day in days if day not in journaled), None)
    record = None if blocking is None else services.paper.get_session(account.id, blocking)

    state: TodayState = "not_run"
    missing: list[str] = []
    if not started:
        state = "not_started"
    elif blocking is None:
        state = "done"
    elif record is not None:
        if record.status is SessionStatus.WAITING_FOR_DATA:
            state, missing = "waiting_for_data", missing_symbols(record.reason)
        elif record.status is SessionStatus.FAILED:
            state, missing = "failed", missing_symbols(record.reason)

    latest_date = history[-1].session_date if history else None
    latest = None if latest_date is None else _account_session(services, account, latest_date)
    entry = None if latest is None else latest.entry
    return TodayAccount(
        account_id=account.id,
        name=account.name,
        colour=account.colour,
        target=target,
        state=state,
        blocking_date=blocking,
        status=_status_out(record),
        missing=missing,
        latest=latest,
        latest_date=latest_date,
        daily_pnl=None if entry is None else dollars(entry.metrics["equity_change_cents"]),
        daily_return=None if entry is None else entry.metrics["daily_return"],
    )


@router.get("/today", operation_id="getToday")
def get_today(services: ServicesDep) -> TodayOut:
    """Where every active account stands on its calendar's last completed session."""
    now = services.paper_sessions.clock()
    return TodayOut(
        accounts=[_today_account(services, a, now) for a in services.paper.list_accounts()]
    )


@router.get("/{date}", operation_id="getSession")
def get_session(date: dt.date, services: ServicesDep) -> SessionDetail:
    """The full recorded session of every account: all revisions and the diffs between them."""
    accounts: list[AccountSessionDetail] = []
    for account in _accounts_on(services, date):
        base = _account_session(services, account, date)
        revisions = services.paper.entries_between(account.id, date, date, all_revisions=True)
        current = revisions[-1:] if revisions else []
        changes = [
            BarChange(symbol=d.symbol, field=d.field, old=d.old, new=d.new)
            for d in data_revision_diff(current, services.notifier.current_bars)
        ]
        accounts.append(
            AccountSessionDetail(
                **base.model_dump(),
                all_revisions=[entry_view(e) for e in revisions],
                diffs=[_diff(a, b) for a, b in itertools.pairwise(revisions)],
                data_changes=changes,
            )
        )
    return SessionDetail(date=date, accounts=accounts)
