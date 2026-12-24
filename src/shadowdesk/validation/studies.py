"""Study storage: a row in SQLite, the result in one JSON file.

A study is a sweep, a walk-forward or a robustness analysis of a stored run.
It has no status column: its state is derived from its result and its job, so a
killed worker cannot leave a study "running" for ever.
"""

from __future__ import annotations

import builtins
import datetime as dt
import re
import secrets
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Row, Select, delete, insert, literal_column, select, update

from shadowdesk.data.store import atomic_write_text
from shadowdesk.db.engine import Database
from shadowdesk.db.models import Job, StudyRow
from shadowdesk.jobs.models import JobState

STUDY_ID_RE = re.compile(r"^s-\d{8}-\d{6}-[0-9a-f]{6}$")
JOB_MISSING = "The study's job no longer exists."
NO_RESULT = "The job finished without saving a result."


class StudyNotFoundError(KeyError):
    pass


class StudyKind(StrEnum):
    SWEEP = "sweep"
    WALK_FORWARD = "walk_forward"
    ROBUSTNESS = "robustness"


@dataclass(frozen=True)
class Study:
    study_id: str
    kind: StudyKind
    state: JobState
    created_at: dt.datetime
    finished_at: dt.datetime | None
    research_family: str
    base_run_id: str
    job_id: str | None
    label: str
    request: dict[str, Any]
    post_vault: bool
    error: str | None


def _query() -> Select[Any]:
    return select(
        StudyRow.__table__,
        Job.id.label("job_row_id"),
        Job.state.label("job_state"),
        Job.error.label("job_error"),
    ).outerjoin(Job, Job.id == StudyRow.job_id)


def _state(row: Row[Any]) -> tuple[JobState, str | None]:
    """The study's state and error; a job that ended without finishing the study has failed."""
    if row.finished_at is not None:
        return JobState.SUCCEEDED, None
    if row.job_id is None:
        return JobState.QUEUED, None
    if row.job_row_id is None:
        return JobState.FAILED, JOB_MISSING
    state = JobState(row.job_state)
    if state is JobState.SUCCEEDED:
        return JobState.FAILED, NO_RESULT
    return state, row.job_error


def _study(row: Row[Any]) -> Study:
    state, error = _state(row)
    return Study(
        study_id=row.study_id,
        kind=StudyKind(row.kind),
        state=state,
        created_at=row.created_at,
        finished_at=row.finished_at,
        research_family=row.research_family,
        base_run_id=row.base_run_id,
        job_id=row.job_id,
        label=row.label,
        request=row.request_json,
        post_vault=row.post_vault,
        error=error,
    )


class StudyStore:
    def __init__(self, root: Path, db: Database) -> None:
        self.root = root
        self.db = db

    def create(
        self,
        kind: StudyKind,
        *,
        family: str,
        base_run_id: str,
        label: str,
        request: BaseModel,
        post_vault: bool,
        now: dt.datetime,
    ) -> Study:
        study_id = f"s-{now.astimezone(dt.UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
        with self.db.write() as conn:
            conn.execute(
                insert(StudyRow).values(
                    study_id=study_id,
                    kind=kind.value,
                    created_at=now,
                    research_family=family,
                    base_run_id=base_run_id,
                    label=label,
                    request_json=request.model_dump(mode="json"),
                    post_vault=post_vault,
                )
            )
        return self.get(study_id)

    def attach_job(self, study_id: str, job_id: str) -> None:
        self._update(study_id, job_id=job_id)

    def delete(self, study_id: str) -> None:
        """Drop a study that never got a job."""
        self._check(study_id)
        with self.db.write() as conn:
            conn.execute(delete(StudyRow).where(StudyRow.study_id == study_id))

    def finish(self, study_id: str, result: BaseModel, now: dt.datetime) -> None:
        """Save the result, then mark the study finished (never the other way round)."""
        self.get(study_id)  # no file for an unknown study
        atomic_write_text(result.model_dump_json(indent=2), self._path(study_id))
        self._update(study_id, finished_at=now)

    def get(self, study_id: str) -> Study:
        self._check(study_id)
        with self.db.read() as conn:
            row = conn.execute(_query().where(StudyRow.study_id == study_id)).first()
        if row is None:
            raise StudyNotFoundError(study_id)
        return _study(row)

    def result[T: BaseModel](self, study_id: str, model: type[T]) -> T | None:
        """The finished study's result, ``None`` while there is none to trust."""
        if self.get(study_id).finished_at is None:
            return None
        return model.model_validate_json(self._path(study_id).read_text(encoding="utf-8"))

    def list(
        self, *, kind: StudyKind | None = None, base_run_id: str | None = None, limit: int = 50
    ) -> builtins.list[Study]:
        """Studies, newest first."""
        query = _query()
        if kind is not None:
            query = query.where(StudyRow.kind == kind.value)
        if base_run_id is not None:
            query = query.where(StudyRow.base_run_id == base_run_id)
        query = query.order_by(StudyRow.created_at.desc(), literal_column("studies.rowid").desc())
        with self.db.read() as conn:
            return [_study(row) for row in conn.execute(query.limit(limit))]

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _check(study_id: str) -> None:
        if not STUDY_ID_RE.fullmatch(study_id):
            raise StudyNotFoundError(study_id)

    def _path(self, study_id: str) -> Path:
        self._check(study_id)
        return self.root / f"{study_id}.json"

    def _update(self, study_id: str, **values: object) -> None:
        self._check(study_id)
        with self.db.write() as conn:
            changed = conn.execute(
                update(StudyRow).where(StudyRow.study_id == study_id).values(**values)
            ).rowcount
        if not changed:
            raise StudyNotFoundError(study_id)
