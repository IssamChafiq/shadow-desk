"""Walk-forward: parameters chosen on past data only, judged on what follows.

Computing a walk-forward is not available yet.
"""

from __future__ import annotations

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.core.config import RunConfig
from shadowdesk.jobs.models import ProgressSink
from shadowdesk.validation.models import (
    StudyOut,
    WalkForwardOut,
    WalkForwardRequest,
    WalkForwardResult,
)
from shadowdesk.validation.service import StudyService
from shadowdesk.validation.studies import Study, StudyKind

WALK_FORWARD = "walk_forward"


class WalkForwardService(StudyService[WalkForwardRequest, WalkForwardResult]):
    kind = StudyKind.WALK_FORWARD
    job_kind = WALK_FORWARD
    request_model = WalkForwardRequest
    result_model = WalkForwardResult

    def validate(self, request: WalkForwardRequest, config: RunConfig) -> str:
        raise NotImplementedError("walk-forward is not available yet")

    def compute(
        self, study: Study, request: WalkForwardRequest, config: RunConfig, ctx: ProgressSink
    ) -> WalkForwardResult:
        raise NotImplementedError("walk-forward is not available yet")

    def detail(self, study_id: str) -> WalkForwardOut:
        """The walk-forward; ``trials`` judges the stitched out-of-sample curve."""
        study = self.study(study_id)
        result = self.deps.studies.result(study_id, WalkForwardResult)
        return WalkForwardOut(
            study=StudyOut.of(study),
            request=WalkForwardRequest.model_validate(study.request),
            trials=self.deps.contexts.for_metrics(
                study.research_family,
                result.metrics if result is not None else Metrics(),
                study.post_vault,
            ),
            result=result,
        )
