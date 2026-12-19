from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from shadowdesk.analytics.metrics import METRIC_DEFINITIONS
from shadowdesk.api.deps import JobRunnerDep, RunServiceDep
from shadowdesk.api.schemas.data import JobAccepted
from shadowdesk.api.schemas.runs import RunDetail, RunRequest, RunSummary
from shadowdesk.core.config import RunConfig
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.runs.service import RunSetupError
from shadowdesk.runs.store import RunNotFoundError

router = APIRouter(prefix="/runs", tags=["runs"])


def _invalid(errors: list[dict[str, Any]]) -> RequestValidationError:
    return RequestValidationError(errors)


def _prefixed(exc: ValidationError, *prefix: str) -> RequestValidationError:
    return _invalid(
        [
            {"loc": ("body", *prefix, *err["loc"]), "msg": err["msg"], "type": err["type"]}
            for err in exc.errors(include_url=False)
        ]
    )


def build_config(request: RunRequest, service: RunServiceDep) -> RunConfig:
    """Merge the request with the configured cost defaults into a frozen :class:`RunConfig`."""
    overrides = request.execution.model_dump(exclude_none=True) if request.execution else {}
    try:
        execution = ExecutionConfig.model_validate(
            {**service.default_execution().model_dump(), **overrides}
        )
    except ValidationError as exc:
        raise _prefixed(exc, "execution") from exc
    try:
        return RunConfig.model_validate(
            {**request.model_dump(exclude={"execution"}), "execution": execution}
        )
    except ValidationError as exc:
        raise _prefixed(exc) from exc


@router.post("", operation_id="createRun", status_code=status.HTTP_202_ACCEPTED)
def create_run(request: RunRequest, service: RunServiceDep, jobs: JobRunnerDep) -> JobAccepted:
    """Validate a backtest request and start it as a job; the job result holds the ``run_id``."""
    config = build_config(request, service)
    try:
        fn = service.job(config)
    except RunSetupError as exc:
        raise _invalid(
            [{"loc": ("body", exc.field), "msg": exc.message, "type": "value_error"}]
        ) from exc
    target = config.universe or f"{len(config.symbols or [])} symbol(s)"
    job = jobs.submit("backtest", f"Backtest {config.strategy} on {target}", fn)
    return JobAccepted(job_id=job.id, state=job.state)


@router.get("", operation_id="listRuns")
def list_runs(service: RunServiceDep) -> list[RunSummary]:
    """Stored runs, most recent first."""
    return [RunSummary.of(r) for r in service.store.list()]


@router.get("/{run_id}", operation_id="getRun")
def get_run(run_id: str, service: RunServiceDep) -> RunDetail:
    """Config, assumptions, metrics, benchmark, costs and warnings of one run."""
    try:
        record = service.store.load(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown run {run_id}") from exc
    return RunDetail.model_validate(
        {**record.model_dump(), "metric_definitions": METRIC_DEFINITIONS}
    )
