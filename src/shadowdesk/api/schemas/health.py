from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Liveness, versions and data freshness."""

    status: Literal["ok"] = "ok"
    app_version: str
    python_version: str
    git_commit: str | None = Field(
        description="Short commit hash of the running code, null outside a git checkout."
    )
    paper_only: Literal[True] = Field(
        default=True, description="Always true: Shadow Desk never connects to a broker."
    )
    latest_session: dt.date | None = Field(
        default=None,
        description="Most recent session date present in the market-data store; "
        "null until data has been ingested.",
    )
    worker_online: bool = Field(
        default=False,
        description="A job worker sent a heartbeat recently; queued jobs wait while it is false.",
    )
    queued_jobs: int = Field(default=0, description="Jobs waiting for the worker.")
    running_jobs: int = Field(default=0, description="Jobs the worker is running now.")
