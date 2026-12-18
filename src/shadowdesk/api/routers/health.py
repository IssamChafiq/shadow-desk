from __future__ import annotations

import platform

from fastapi import APIRouter

from shadowdesk import __version__
from shadowdesk.api.schemas.health import HealthResponse
from shadowdesk.settings import PROJECT_ROOT
from shadowdesk.versioning import read_git_commit

router = APIRouter(tags=["system"])


@router.get("/health", operation_id="getHealth")
def get_health() -> HealthResponse:
    """Liveness probe with code version; data freshness is null until data is ingested."""
    return HealthResponse(
        app_version=__version__,
        python_version=platform.python_version(),
        git_commit=read_git_commit(PROJECT_ROOT),
        latest_session=None,
    )
