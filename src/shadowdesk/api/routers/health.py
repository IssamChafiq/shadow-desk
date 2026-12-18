from __future__ import annotations

import platform

from fastapi import APIRouter

from shadowdesk import __version__
from shadowdesk.api.deps import DataServiceDep
from shadowdesk.api.schemas.health import HealthResponse
from shadowdesk.settings import PROJECT_ROOT
from shadowdesk.versioning import read_git_commit

router = APIRouter(tags=["system"])


@router.get("/health", operation_id="getHealth")
def get_health(service: DataServiceDep) -> HealthResponse:
    """Liveness probe with code version and data freshness."""
    return HealthResponse(
        app_version=__version__,
        python_version=platform.python_version(),
        git_commit=read_git_commit(PROJECT_ROOT),
        latest_session=service.store.latest_session(),
    )
