"""Request-scoped access to application services held on ``app.state``."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, cast

from fastapi import Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError

from shadowdesk.data.service import DataService
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.runs.service import RunService, RunSetupError
from shadowdesk.runs.store import RunNotFoundError
from shadowdesk.services import Services
from shadowdesk.settings import Settings
from shadowdesk.settings_service import SettingsService
from shadowdesk.validation.studies import StudyNotFoundError


def get_data_service(request: Request) -> DataService:
    return cast(DataService, request.app.state.data_service)


def get_job_queue(request: Request) -> JobQueue:
    return cast(JobQueue, request.app.state.job_queue)


def get_run_service(request: Request) -> RunService:
    return cast(RunService, request.app.state.run_service)


def get_services(request: Request) -> Services:
    return cast(Services, request.app.state.services)


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_settings_service(request: Request) -> SettingsService:
    return cast(SettingsService, request.app.state.services.settings)


@contextmanager
def domain_errors() -> Iterator[None]:
    """Turn the services' errors into problem responses.

    A :class:`RunSetupError` (a vault refusal included) is a 422 on its field, an
    unknown run or study a 404.
    """
    try:
        yield
    except RunSetupError as exc:
        raise RequestValidationError(
            [{"loc": ("body", exc.field), "msg": exc.message, "type": "value_error"}]
        ) from exc
    except RunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown run {exc.args[0]}") from exc
    except StudyNotFoundError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"unknown study {exc.args[0]}"
        ) from exc


DataServiceDep = Annotated[DataService, Depends(get_data_service)]
JobQueueDep = Annotated[JobQueue, Depends(get_job_queue)]
RunServiceDep = Annotated[RunService, Depends(get_run_service)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
SettingsServiceDep = Annotated[SettingsService, Depends(get_settings_service)]
ServicesDep = Annotated[Services, Depends(get_services)]
