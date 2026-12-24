"""FastAPI application factory."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any, Literal

import structlog
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.telemetry import TelemetryConfig

from shadowdesk import __version__
from shadowdesk.api.problems import install_problem_handlers
from shadowdesk.api.routers import (
    data,
    health,
    jobs,
    leaderboard,
    notifications,
    overlays,
    paper,
    runs,
    sessions,
    strategies,
    sweeps,
    trials,
    universes,
    validation,
    vault,
    walkforward,
)
from shadowdesk.api.routers import settings as settings_router
from shadowdesk.api.schemas.problem import ProblemDetail
from shadowdesk.data.ingest import Clock
from shadowdesk.data.service import ProviderFactory
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.worker import Worker
from shadowdesk.log import configure_logging, get_logger
from shadowdesk.services import build_data_service, build_services
from shadowdesk.settings import PROJECT_ROOT, get_settings

API_PREFIX = "/api/v1"

#: Every error is an RFC 9457 problem; declaring it keeps the generated client honest.
PROBLEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": ProblemDetail, "description": description}
    for status, description in (
        (404, "Not found"),
        (409, "Conflict"),
        (422, "Validation failed (field errors in `errors`)"),
        (500, "Internal error"),
    )
}
REQUEST_ID_HEADER = "X-Request-ID"
NO_TELEMETRY: TelemetryConfig = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}
WEB_DIST = PROJECT_ROOT / "web" / "dist"

log = get_logger(__name__)


async def _request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Bind a correlation id to every log line emitted while serving this request."""
    request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    response = await call_next(request)
    response.headers[REQUEST_ID_HEADER] = request_id
    return response


def _mount_web(app: FastAPI, dist: Path) -> None:
    """Serve the production web build (``just start``) with SPA fallback routing."""
    index = dist / "index.html"
    if not index.is_file():
        return
    dist = dist.resolve()
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist):
            return FileResponse(candidate)
        return FileResponse(index)


def _openapi_31_event_streams(app: FastAPI) -> None:
    """Describe SSE responses in plain OpenAPI 3.1.

    FastAPI writes ``itemSchema`` (OpenAPI 3.2) for ``text/event-stream``, which
    the client generator rejects. The stream is consumed with ``EventSource``,
    not the generated client, so the response is declared as text whose events
    carry a ``JobEvent`` as JSON ``data``.
    """
    build = app.openapi

    def openapi() -> dict[str, Any]:
        schema = build()
        for operations in schema.get("paths", {}).values():
            for operation in operations.values():
                for response in operation.get("responses", {}).values():
                    stream = response.get("content", {}).get("text/event-stream")
                    if stream is not None and "itemSchema" in stream:
                        del stream["itemSchema"]
                        stream["schema"] = {
                            "type": "string",
                            "description": "Server-Sent Events; each event's data is a "
                            "JSON JobEvent and its event name the event type.",
                        }
        return schema

    app.openapi = openapi  # type: ignore[method-assign]


WorkerMode = Literal["external", "embedded"]


def create_app(
    web_dist: Path | None = WEB_DIST,
    *,
    providers: ProviderFactory | None = None,
    clock: Clock | None = None,
    worker: WorkerMode = "external",
) -> FastAPI:
    """Build the API.

    Jobs are queued in SQLite and run by ``shadowdesk worker`` (``external``,
    the default). ``embedded`` runs the same worker loop on threads inside the
    API process, for tests. ``providers`` and ``clock`` are injectable so tests
    stay offline.
    """
    settings = get_settings()
    configure_logging(settings.paths.logs_dir)
    services = build_services(settings, providers=providers, clock=clock)
    services.runs.store.sync_index()
    embedded: Worker | None = None
    if worker == "embedded":
        embedded = Worker(
            services.queue,
            settings=settings.worker,
            execute=partial(execute_job, services),
            executor=ThreadPoolExecutor(
                max_workers=settings.worker.processes + 2, thread_name_prefix="job"
            ),
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if embedded is not None:
            embedded.start()
        try:
            yield
        finally:
            if embedded is not None:
                embedded.stop()
            services.close()

    app = FastAPI(
        lifespan=lifespan,
        title="Shadow Desk API",
        version=__version__,
        summary="Local, paper-only quantitative trading laboratory.",
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        # No telemetry: FastAPI's OpenTelemetry hooks stay off.
        telemetry=NO_TELEMETRY,
    )
    app.state.settings = settings
    app.state.services = services
    app.state.job_queue = services.queue
    app.state.data_service = services.data
    app.state.run_service = services.runs
    _openapi_31_event_streams(app)
    install_problem_handlers(app)
    app.middleware("http")(_request_context)

    v1 = APIRouter(prefix=API_PREFIX, responses=PROBLEM_RESPONSES)
    v1.include_router(health.router)
    v1.include_router(universes.router)
    v1.include_router(data.router)
    v1.include_router(jobs.router)
    v1.include_router(strategies.router)
    v1.include_router(runs.router)
    v1.include_router(trials.router)
    v1.include_router(sweeps.router)
    v1.include_router(walkforward.router)
    v1.include_router(validation.router)
    v1.include_router(vault.router)
    v1.include_router(overlays.router)
    v1.include_router(paper.router)
    v1.include_router(sessions.router)
    v1.include_router(leaderboard.router)
    v1.include_router(notifications.router)
    v1.include_router(settings_router.router)
    app.include_router(v1)

    if web_dist is not None:
        _mount_web(app, web_dist)

    log.info("api_created", version=__version__, host=settings.api.host, port=settings.api.port)
    return app


__all__ = ["build_data_service", "create_app"]
