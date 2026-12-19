"""FastAPI application factory."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import structlog
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from shadowdesk import __version__
from shadowdesk.api.problems import install_problem_handlers
from shadowdesk.api.routers import data, health, jobs, runs, strategies, universes
from shadowdesk.api.schemas.problem import ProblemDetail
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.ingest import Clock
from shadowdesk.data.providers import build_providers
from shadowdesk.data.quality import QualityRepository
from shadowdesk.data.service import DataService, ProviderFactory
from shadowdesk.data.store import MarketDataStore
from shadowdesk.data.universes import UniverseRegistry
from shadowdesk.jobs.runner import JobRunner
from shadowdesk.log import configure_logging, get_logger
from shadowdesk.runs.service import RunService
from shadowdesk.runs.store import RunStore
from shadowdesk.settings import CONFIG_DIR, PROJECT_ROOT, Settings, get_settings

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


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def build_data_service(
    settings: Settings,
    *,
    providers: ProviderFactory | None = None,
    clock: Clock | None = None,
    universes_dir: Path | None = None,
) -> DataService:
    data_dir = settings.paths.data_dir
    store = MarketDataStore(data_dir, settings.data.providers)
    return DataService(
        store=store,
        quality=QualityRepository(store.quality_path, data_dir / "quality"),
        universes=UniverseRegistry(
            universes_dir or CONFIG_DIR / "universes", settings.paths.user_universes_dir
        ),
        providers=providers or (lambda: build_providers(settings)),
        settings=settings.data,
        clock=clock or _utc_now,
    )


def create_app(
    web_dist: Path | None = WEB_DIST,
    *,
    providers: ProviderFactory | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Build the API. ``providers`` and ``clock`` are injectable so tests stay offline."""
    settings = get_settings()
    configure_logging(settings.paths.logs_dir)
    job_runner = JobRunner()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        job_runner.shutdown()

    app = FastAPI(
        lifespan=lifespan,
        title="Shadow Desk API",
        version=__version__,
        summary="Local, paper-only quantitative trading laboratory.",
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    app.state.job_runner = job_runner
    data_service = build_data_service(settings, providers=providers, clock=clock)
    app.state.data_service = data_service
    app.state.run_service = RunService(
        data=data_service,
        store=RunStore(settings.paths.results_dir / "runs"),
        default_execution=lambda: ExecutionConfig.from_costs(settings.costs),
        clock=clock or _utc_now,
    )
    install_problem_handlers(app)
    app.middleware("http")(_request_context)

    v1 = APIRouter(prefix=API_PREFIX, responses=PROBLEM_RESPONSES)
    v1.include_router(health.router)
    v1.include_router(universes.router)
    v1.include_router(data.router)
    v1.include_router(jobs.router)
    v1.include_router(strategies.router)
    v1.include_router(runs.router)
    app.include_router(v1)

    if web_dist is not None:
        _mount_web(app, web_dist)

    log.info("api_created", version=__version__, host=settings.api.host, port=settings.api.port)
    return app
