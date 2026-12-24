"""What each kind of job does, and how a job body is run and its outcome recorded.

A job is a ``kind`` and a JSON ``payload``. :data:`HANDLERS` maps each kind to
a function of the services, the payload and a :class:`JobContext`.
:func:`execute_job` runs one and records how it ended; it never raises.

In the worker, jobs run in child processes: :func:`run_in_child` is the
importable entry point a spawned process calls, building its own services
from the settings on first use.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import multiprocessing
import os
import signal
import threading
import time
from collections.abc import Callable
from typing import Any

import structlog

from shadowdesk.core.config import RunConfig
from shadowdesk.jobs.context import JobContext
from shadowdesk.jobs.models import EventLevel, JobCancelledError, JobState, Lane
from shadowdesk.log import configure_logging, get_logger
from shadowdesk.paper.models import AccountState, PaperAccount, SessionStatus
from shadowdesk.paper.scheduler import PAPER_SESSION, retry_policy
from shadowdesk.paper.session import PaperSessionError, SessionResult
from shadowdesk.runs.service import RunSetupError
from shadowdesk.services import Services, build_services
from shadowdesk.settings import get_settings
from shadowdesk.validation.robustness import ROBUSTNESS
from shadowdesk.validation.sweeps import SWEEP
from shadowdesk.validation.walk_forward import WALK_FORWARD

log = get_logger(__name__)

Handler = Callable[[Services, dict[str, Any], JobContext], dict[str, Any]]

BACKTEST = "backtest"
DATA_REFRESH = "data_refresh"


def _backtest(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    config = RunConfig.model_validate(payload["config"])
    return services.runs.run_job(config, ctx)


def _data_refresh(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    return services.data.refresh(payload["symbols"], full=bool(payload["full"]), ctx=ctx)


def _sweep(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    return services.sweeps.run_job(payload, ctx)


def _walk_forward(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    return services.walk_forward.run_job(payload, ctx)


def _robustness(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    return services.robustness.run_job(payload, ctx)


_account_locks: dict[str, threading.Lock] = {}
_account_locks_guard = threading.Lock()


def account_lock(account_id: str) -> threading.Lock:
    """The lock that lets one session of an account run at a time in this process."""
    with _account_locks_guard:
        return _account_locks.setdefault(account_id, threading.Lock())


def _after_waiting(services: Services, result: SessionResult, now: dt.datetime) -> SessionResult:
    """Schedule the next look for missing bars, or give up and mark the day failed."""
    record = services.paper.get_session(result.account_id, result.session_date)
    attempts = record.attempts if record is not None else 1
    retry_at = retry_policy(attempts, now)
    if retry_at is not None:
        services.paper.upsert_session(
            result.account_id,
            result.session_date,
            SessionStatus.WAITING_FOR_DATA,
            reason=result.reason,
            next_retry_at=retry_at,
        )
        return result
    reason = f"gave up after {attempts} attempts; {result.reason or 'bars missing'}"
    services.paper.upsert_session(
        result.account_id, result.session_date, SessionStatus.FAILED, reason=reason
    )
    return dataclasses.replace(result, status=SessionStatus.FAILED, reason=reason)


def _run_today(
    services: Services, payload: dict[str, Any], ctx: JobContext, accounts: list[PaperAccount]
) -> dict[str, Any]:
    sessions = services.paper_sessions
    target = dt.date.fromisoformat(payload["date"]) if payload.get("date") else None
    for outcome in sessions.ingest(accounts):
        if outcome.error:
            ctx.report(f"ingest {outcome.symbol}: {outcome.error}", level=EventLevel.WARN)
    summary: dict[str, Any] = {}
    for index, account in enumerate(accounts):
        ctx.raise_if_cancelled()
        ctx.progress(index / max(len(accounts), 1), f"Session for {account.name}")
        with account_lock(account.id):
            results = sessions.run_until(account.id, target)
            now = sessions.clock()
            final: list[SessionResult] = []
            for result in results:
                if result.status is SessionStatus.WAITING_FOR_DATA:
                    result = _after_waiting(services, result, now)
                final.append(result)
                services.notifier.on_result(account, result)
        summary[account.id] = [
            {"date": r.session_date.isoformat(), "status": r.status.value, "reason": r.reason}
            for r in final
        ]
        for r in final:
            if r.status is not SessionStatus.DONE:
                ctx.report(
                    f"{account.name} {r.session_date}: {r.status.value} ({r.reason})",
                    level=EventLevel.WARN,
                )
    return {"mode": "run_today", "accounts": summary}


def _recompute(
    services: Services, payload: dict[str, Any], ctx: JobContext, accounts: list[PaperAccount]
) -> dict[str, Any]:
    day = dt.date.fromisoformat(payload["date"])
    summary: dict[str, Any] = {}
    errors: list[str] = []
    for account in accounts:
        ctx.raise_if_cancelled()
        with account_lock(account.id):
            try:
                entry = services.paper_sessions.recompute(account.id, day)
            except PaperSessionError as exc:
                errors.append(f"{account.name}: {exc}")
                summary[account.id] = {"status": "failed", "reason": str(exc)}
            else:
                summary[account.id] = {"status": "done", "revision": entry.revision}
    if errors:
        raise PaperSessionError("; ".join(errors))
    return {"mode": "recompute", "date": day.isoformat(), "accounts": summary}


def _paper_session(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    """Advance paper accounts: ``run_today`` catches them up, ``recompute`` replays one day.

    Both modes serialise per account (:func:`account_lock`), and the job runs on
    the data lane with limit 1, so sessions never overlap bar ingestion.
    """
    mode = payload.get("mode")
    wanted = payload.get("accounts")
    calendar = payload.get("calendar")
    accounts = [
        a
        for a in services.paper.list_accounts()
        if a.state is AccountState.ACTIVE
        and (wanted is None or a.id in wanted)
        and (calendar is None or a.calendar == calendar)
    ]
    if mode == "run_today":
        return _run_today(services, payload, ctx, accounts)
    if mode == "recompute":
        if wanted is None or not payload.get("date"):
            raise ValueError("recompute needs accounts and a date")
        return _recompute(services, payload, ctx, accounts)
    raise ValueError(f"unknown paper_session mode {mode!r}")


HANDLERS: dict[str, Handler] = {
    BACKTEST: _backtest,
    DATA_REFRESH: _data_refresh,
    PAPER_SESSION: _paper_session,
    SWEEP: _sweep,
    WALK_FORWARD: _walk_forward,
    ROBUSTNESS: _robustness,
}
LANES: dict[str, Lane] = {
    BACKTEST: Lane.COMPUTE,
    DATA_REFRESH: Lane.DATA,
    PAPER_SESSION: Lane.DATA,
    SWEEP: Lane.STUDY,
    WALK_FORWARD: Lane.STUDY,
    ROBUSTNESS: Lane.STUDY,
}


def execute_job(services: Services, job_id: str, kind: str, payload: dict[str, Any]) -> JobState:
    """Run one claimed job to its end and record the final state."""
    queue = services.queue
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(job_id=job_id)
    ctx = JobContext(queue, job_id)
    started = time.perf_counter()
    try:
        handler = HANDLERS.get(kind)
        if handler is None:
            raise ValueError(f"unknown job kind {kind!r}")
        result = handler(services, payload, ctx)
    except JobCancelledError:
        state, message, result, error = JobState.CANCELLED, "Cancelled", None, None
    except RunSetupError as exc:
        state, message, result, error = (
            JobState.FAILED,
            f"Failed: {exc.message}",
            None,
            exc.message,
        )
    except Exception as exc:
        log.error("job_failed", kind=kind, exc_info=exc)
        state, message, result, error = JobState.FAILED, f"Failed: {exc}", None, str(exc)
    else:
        if queue.cancel_requested(job_id):
            state, message = JobState.CANCELLED, "Cancelled"
        else:
            state, message = JobState.SUCCEEDED, "Done"
        error = None
    queue.finish(job_id, state, message, result=result, error=error)
    log.info(
        "job_finished",
        kind=kind,
        state=state.value,
        duration_s=round(time.perf_counter() - started, 3),
    )
    structlog.contextvars.clear_contextvars()
    return state


# --------------------------------------------------------------------- child processes

_child_services: Services | None = None


def _exit_with_parent() -> None:
    """End this process as soon as the worker that spawned it is gone.

    Without this, killing the worker would leave its children running jobs
    that nobody heartbeats; the reaper would then fail a job that is still
    writing results.
    """
    parent = multiprocessing.parent_process()
    if parent is None:
        return
    while True:
        time.sleep(1.0)
        if not parent.is_alive():
            os._exit(1)


def child_initializer() -> None:
    """Runs once in each worker child process."""
    # Ctrl+C reaches the whole console group; only the worker decides when children stop.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    threading.Thread(target=_exit_with_parent, name="parent-watch", daemon=True).start()


def run_in_child(job_id: str, kind: str, payload: dict[str, Any]) -> str:
    """Entry point of a job in a worker child process (must stay importable)."""
    global _child_services
    if _child_services is None:
        settings = get_settings()
        configure_logging(settings.paths.logs_dir)
        _child_services = build_services(settings, migrate=False)
    return execute_job(_child_services, job_id, kind, payload).value
