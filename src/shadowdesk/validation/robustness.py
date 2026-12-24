"""Robustness of one run: how much of it depends on luck, costs and the start date.

Nothing is selected from these variations, so none of them is a trial. Computing the analysis is not available yet.
"""

from __future__ import annotations

from shadowdesk.core.config import RunConfig
from shadowdesk.jobs.models import ProgressSink
from shadowdesk.validation.models import (
    RobustnessOut,
    RobustnessRequest,
    RobustnessResult,
    StudyOut,
)
from shadowdesk.validation.service import StudyService
from shadowdesk.validation.studies import Study, StudyKind

ROBUSTNESS = "robustness"


class RobustnessService(StudyService[RobustnessRequest, RobustnessResult]):
    kind = StudyKind.ROBUSTNESS
    job_kind = ROBUSTNESS
    request_model = RobustnessRequest
    result_model = RobustnessResult

    def validate(self, request: RobustnessRequest, config: RunConfig) -> str:
        raise NotImplementedError("robustness analysis is not available yet")

    def compute(
        self, study: Study, request: RobustnessRequest, config: RunConfig, ctx: ProgressSink
    ) -> RobustnessResult:
        raise NotImplementedError("robustness analysis is not available yet")

    def detail(self, study_id: str) -> RobustnessOut:
        """The analysis; ``trials`` judges the run it was made of."""
        study = self.study(study_id)
        record = self.deps.runs.store.load(study.base_run_id)
        return RobustnessOut(
            study=StudyOut.of(study),
            request=RobustnessRequest.model_validate(study.request),
            trials=self.deps.contexts.for_metrics(
                study.research_family, record.metrics, study.post_vault
            ),
            result=self.deps.studies.result(study_id, RobustnessResult),
        )
