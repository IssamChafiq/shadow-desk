"""The life of a study, shared by sweeps, walk-forwards and robustness analyses.

``submit`` checks the request and queues a job; ``run_job`` computes the result
in the worker. A study starts from a stored run and always uses the reference
engine, whatever engine made the run.
"""

from __future__ import annotations

import datetime as dt
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, cast

from pydantic import BaseModel, ValidationError

from shadowdesk.core.config import RunConfig
from shadowdesk.engines.base import RunStoppedError
from shadowdesk.jobs.models import JobCancelledError, Lane, ProgressSink
from shadowdesk.jobs.queue import JobQueue
from shadowdesk.runs.models import RunRecord
from shadowdesk.runs.service import RunService, RunSetupError
from shadowdesk.validation.context import TrialContexts
from shadowdesk.validation.models import StudyRequest
from shadowdesk.validation.studies import Study, StudyKind, StudyNotFoundError, StudyStore
from shadowdesk.validation.trials import TrialRegistry
from shadowdesk.validation.vault import VaultService

LABEL_LENGTH = 200


@dataclass(frozen=True)
class ValidationDeps:
    runs: RunService
    studies: StudyStore
    trials: TrialRegistry
    contexts: TrialContexts
    vault: VaultService
    queue: JobQueue
    clock: Callable[[], dt.datetime]
    processes: int
    """Pool processes one study may use: one less than the worker's backtest processes."""


class StudyService[Req: StudyRequest, Res: BaseModel](ABC):
    kind: ClassVar[StudyKind]
    job_kind: ClassVar[str]
    request_model: ClassVar[type[StudyRequest]]
    result_model: ClassVar[type[BaseModel]]

    def __init__(self, deps: ValidationDeps) -> None:
        self.deps = deps

    @abstractmethod
    def validate(self, request: Req, config: RunConfig) -> str:
        """Refuse an impossible study (:class:`RunSetupError`); return its label."""

    @abstractmethod
    def compute(self, study: Study, request: Req, config: RunConfig, ctx: ProgressSink) -> Res:
        """The study's result, computed in the worker."""

    def base_config(self, request: Req) -> tuple[RunRecord, RunConfig]:
        """The stored run and its config on the reference engine, request dates applied."""
        record = self.deps.runs.store.load(request.run_id)
        start: dt.date | None = getattr(request, "start", None)
        end: dt.date | None = getattr(request, "end", None)
        data = record.config.model_dump()
        data["engine"] = "reference"
        data["start"] = start or record.config.start
        data["end"] = end or record.config.end
        try:
            config = RunConfig.model_validate(data)
        except ValidationError as exc:
            message = exc.errors()[0]["msg"].removeprefix("Value error, ")
            raise RunSetupError("end" if end is not None else "start", message) from exc
        return record, config

    def submit(self, request: Req) -> Study:
        """Check the request, create the study and queue its job."""
        record, config = self.base_config(request)
        label = self.validate(request, config)[:LABEL_LENGTH]
        self.deps.vault.check(config.start, config.end)
        study = self.deps.studies.create(
            self.kind,
            family=config.research_family,
            base_run_id=record.run_id,
            label=label,
            request=request,
            post_vault=self.deps.vault.post_vault(),
            now=self.deps.clock(),
        )
        job_id: str | None = None
        try:
            payload = {"study_id": study.study_id}
            job_id = self.deps.queue.submit(self.job_kind, label, payload, Lane.STUDY).id
            self.deps.studies.attach_job(study.study_id, job_id)
        except BaseException:
            # A study without a job would read "queued" for ever.
            if job_id is not None:
                self.deps.queue.cancel(job_id)
            self.deps.studies.delete(study.study_id)
            raise
        return self.deps.studies.get(study.study_id)

    def study(self, study_id: str) -> Study:
        """A study of this service's kind; another kind's id is not found."""
        study = self.deps.studies.get(study_id)
        if study.kind is not self.kind:
            raise StudyNotFoundError(study_id)
        return study

    def run_job(self, payload: dict[str, Any], ctx: ProgressSink) -> dict[str, Any]:
        """The study's job: check the vault again, compute, save the result."""
        study = self.study(payload["study_id"])
        job_id: str | None = getattr(ctx, "job_id", None)
        # The worker may claim the job before ``submit`` has attached it.
        if study.job_id is None and job_id is not None:
            self.deps.studies.attach_job(study.study_id, job_id)
        ctx.raise_if_cancelled()
        request = cast("Req", self.request_model.model_validate(study.request))
        _, config = self.base_config(request)
        self.deps.vault.check(config.start, config.end)
        ctx.report(study.label, progress=0.0)
        try:
            result = self.compute(study, request, config, ctx)
        except RunStoppedError as exc:
            raise JobCancelledError from exc
        # A cancelled job must not leave a finished study. ``ctx`` looks for a cancel
        # request only now and then, so ask the queue itself before saving.
        ctx.raise_if_cancelled()
        if job_id is not None and self.deps.queue.cancel_requested(job_id):
            raise JobCancelledError
        self.deps.studies.finish(study.study_id, result, self.deps.clock())
        summary = f"Study {study.study_id}: {study.label}"
        ctx.report(summary, progress=1.0)
        return {"study_id": study.study_id, "summary": summary}
