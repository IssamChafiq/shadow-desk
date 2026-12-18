from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from shadowdesk.api.deps import JobRunnerDep
from shadowdesk.jobs.runner import JobRecord

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", operation_id="listJobs")
def list_jobs(jobs: JobRunnerDep, limit: int = Query(default=20, ge=1, le=200)) -> list[JobRecord]:
    """Most recent jobs first (in-process)."""
    return jobs.list(limit)


@router.get("/{job_id}", operation_id="getJob")
def get_job(jobs: JobRunnerDep, job_id: str) -> JobRecord:
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown job {job_id}")
    return job


@router.post("/{job_id}/cancel", operation_id="cancelJob")
def cancel_job(jobs: JobRunnerDep, job_id: str) -> JobRecord:
    """Cancel a queued job, or ask a running one to stop after its current step."""
    job = jobs.cancel(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown job {job_id}")
    return job
