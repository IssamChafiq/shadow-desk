from __future__ import annotations

import datetime as dt
import platform

from fastapi import APIRouter

from shadowdesk import __version__
from shadowdesk.api.deps import DataServiceDep, JobQueueDep, SettingsDep
from shadowdesk.api.schemas.health import HealthResponse
from shadowdesk.jobs.models import JobState
from shadowdesk.settings import PROJECT_ROOT
from shadowdesk.versioning import read_git_commit

router = APIRouter(tags=["system"])


@router.get("/health", operation_id="getHealth")
def get_health(service: DataServiceDep, jobs: JobQueueDep, settings: SettingsDep) -> HealthResponse:
    """Liveness probe with code version, data freshness and the job worker's status."""
    counts = jobs.counts()
    return HealthResponse(
        worker_online=jobs.live_workers(dt.timedelta(seconds=settings.worker.stale_after_s)) > 0,
        queued_jobs=counts.get(JobState.QUEUED, 0),
        running_jobs=counts.get(JobState.RUNNING, 0),
        app_version=__version__,
        python_version=platform.python_version(),
        git_commit=read_git_commit(PROJECT_ROOT),
        latest_session=service.store.latest_session(),
    )
