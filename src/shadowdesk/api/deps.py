"""Request-scoped access to application services held on ``app.state``."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import Depends, Request

from shadowdesk.data.service import DataService
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.runs.service import RunService
from shadowdesk.services import Services
from shadowdesk.settings import Settings
from shadowdesk.settings_service import SettingsService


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


DataServiceDep = Annotated[DataService, Depends(get_data_service)]
JobQueueDep = Annotated[JobQueue, Depends(get_job_queue)]
RunServiceDep = Annotated[RunService, Depends(get_run_service)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
SettingsServiceDep = Annotated[SettingsService, Depends(get_settings_service)]
ServicesDep = Annotated[Services, Depends(get_services)]
