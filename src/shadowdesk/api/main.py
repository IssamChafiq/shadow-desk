"""FastAPI application factory."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import structlog
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from shadowdesk import __version__
from shadowdesk.api.problems import install_problem_handlers
from shadowdesk.api.routers import health
from shadowdesk.log import configure_logging, get_logger
from shadowdesk.settings import PROJECT_ROOT, get_settings

API_PREFIX = "/api/v1"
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


def create_app(web_dist: Path | None = WEB_DIST) -> FastAPI:
    settings = get_settings()
    configure_logging(settings.paths.logs_dir)

    app = FastAPI(
        title="Shadow Desk API",
        version=__version__,
        summary="Local, paper-only quantitative trading laboratory.",
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    install_problem_handlers(app)
    app.middleware("http")(_request_context)

    v1 = APIRouter(prefix=API_PREFIX)
    v1.include_router(health.router)
    app.include_router(v1)

    if web_dist is not None:
        _mount_web(app, web_dist)

    log.info("api_created", version=__version__, host=settings.api.host, port=settings.api.port)
    return app
