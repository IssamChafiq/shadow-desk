"""RFC 9457 problem-details error handling."""

from __future__ import annotations

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from shadowdesk.api.schemas.problem import FieldError, ProblemDetail
from shadowdesk.log import get_logger

PROBLEM_JSON = "application/problem+json"

log = get_logger(__name__)


def _phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"


def problem_response(problem: ProblemDetail) -> JSONResponse:
    return JSONResponse(
        status_code=problem.status,
        content=problem.model_dump(exclude_none=True),
        media_type=PROBLEM_JSON,
    )


async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else None
    problem = ProblemDetail(
        title=_phrase(exc.status_code),
        status=exc.status_code,
        detail=detail,
        instance=request.url.path,
    )
    response = problem_response(problem)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    errors = [
        FieldError(loc=list(err.get("loc", ())), msg=str(err.get("msg", "")), type=str(err["type"]))
        for err in exc.errors()
    ]
    problem = ProblemDetail(
        title="Validation failed",
        status=422,
        detail="One or more fields are invalid.",
        instance=request.url.path,
        errors=errors,
    )
    return problem_response(problem)


async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_exception", path=request.url.path, exc_info=exc)
    problem = ProblemDetail(
        title="Internal Server Error",
        status=500,
        detail="An unexpected error occurred. See the logs for details.",
        instance=request.url.path,
    )
    return problem_response(problem)


def install_problem_handlers(app: FastAPI) -> None:
    # The decorator form keeps each handler's precise exception type for mypy.
    app.exception_handler(StarletteHTTPException)(_http_exception_handler)
    app.exception_handler(RequestValidationError)(_validation_exception_handler)
    app.exception_handler(Exception)(_unhandled_exception_handler)
