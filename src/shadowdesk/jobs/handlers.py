"""What each kind of job does, and how a job body is run and its outcome recorded.

A job is a ``kind`` and a JSON ``payload``. :data:`HANDLERS` maps each kind to
a function of the services, the payload and a :class:`JobContext`.
:func:`execute_job` runs one and records how it ended; it never raises.

In the worker, jobs run in child processes: :func:`run_in_child` is the
importable entry point a spawned process calls, building its own services
from the settings on first use.
"""

from __future__ import annotations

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
from shadowdesk.jobs.models import JobCancelledError, JobState, Lane
from shadowdesk.log import configure_logging, get_logger
from shadowdesk.runs.service import RunSetupError
from shadowdesk.services import Services, build_services
from shadowdesk.settings import get_settings

log = get_logger(__name__)

Handler = Callable[[Services, dict[str, Any], JobContext], dict[str, Any]]

BACKTEST = "backtest"
DATA_REFRESH = "data_refresh"


def _backtest(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    config = RunConfig.model_validate(payload["config"])
    return services.runs.run_job(config, ctx)


def _data_refresh(services: Services, payload: dict[str, Any], ctx: JobContext) -> dict[str, Any]:
    return services.data.refresh(payload["symbols"], full=bool(payload["full"]), ctx=ctx)


HANDLERS: dict[str, Handler] = {BACKTEST: _backtest, DATA_REFRESH: _data_refresh}
LANES: dict[str, Lane] = {BACKTEST: Lane.COMPUTE, DATA_REFRESH: Lane.DATA}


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
