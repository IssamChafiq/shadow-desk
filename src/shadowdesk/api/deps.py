"""Request-scoped access to application services held on ``app.state``."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import Depends, Request

from shadowdesk.data.service import DataService
from shadowdesk.jobs.runner import JobRunner


def get_data_service(request: Request) -> DataService:
    return cast(DataService, request.app.state.data_service)


def get_job_runner(request: Request) -> JobRunner:
    return cast(JobRunner, request.app.state.job_runner)


DataServiceDep = Annotated[DataService, Depends(get_data_service)]
JobRunnerDep = Annotated[JobRunner, Depends(get_job_runner)]
