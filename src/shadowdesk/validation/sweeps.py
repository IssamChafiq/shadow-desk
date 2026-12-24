"""Parameter sweeps: the same run with other parameter values.

A good configuration surrounded by bad ones is luck; a plateau of good ones is
more likely an effect. Computing a sweep is not available yet.
"""

from __future__ import annotations

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.core.config import RunConfig
from shadowdesk.jobs.models import ProgressSink
from shadowdesk.validation.models import (
    StudyOut,
    SweepOut,
    SweepPoint,
    SweepRequest,
    SweepResult,
)
from shadowdesk.validation.service import StudyService
from shadowdesk.validation.studies import Study, StudyKind

SWEEP = "sweep"


class StoredPoint(SweepPoint):
    """A point as saved: with what its Deflated Sharpe Ratio is computed from on read."""

    sessions: int = 0
    skewness: float | None = None
    kurtosis: float | None = None


class StoredSweepResult(SweepResult):
    points: list[StoredPoint]  # type: ignore[assignment]


def _metrics(point: StoredPoint) -> Metrics:
    return Metrics(
        sharpe=point.sharpe,
        psr=point.psr,
        sessions=point.sessions,
        skewness=point.skewness,
        kurtosis=point.kurtosis,
    )


class SweepService(StudyService[SweepRequest, SweepResult]):
    kind = StudyKind.SWEEP
    job_kind = SWEEP
    request_model = SweepRequest
    result_model = StoredSweepResult

    def validate(self, request: SweepRequest, config: RunConfig) -> str:
        raise NotImplementedError("sweeps are not available yet")

    def compute(
        self, study: Study, request: SweepRequest, config: RunConfig, ctx: ProgressSink
    ) -> SweepResult:
        raise NotImplementedError("sweeps are not available yet")

    def detail(self, study_id: str) -> SweepOut:
        """The sweep with each point's DSR; ``trials`` is the context of the best Sharpe."""
        study = self.study(study_id)
        stored = self.deps.studies.result(study_id, StoredSweepResult)
        stats = self.deps.trials.stats([study.research_family])[study.research_family]
        best = Metrics()
        result: SweepResult | None = None
        if stored is not None:
            points = []
            for point in stored.points:
                metrics = _metrics(point)
                if point.sharpe is not None and (best.sharpe is None or point.sharpe > best.sharpe):
                    best = metrics
                context = self.deps.contexts.for_metrics(
                    study.research_family, metrics, study.post_vault, stats
                )
                shown = point.model_dump(include=set(SweepPoint.model_fields))
                points.append(SweepPoint.model_validate({**shown, "dsr": context.dsr}))
            result = SweepResult(axes=stored.axes, points=points, warnings=stored.warnings)
        return SweepOut(
            study=StudyOut.of(study),
            request=SweepRequest.model_validate(study.request),
            trials=self.deps.contexts.for_metrics(
                study.research_family, best, study.post_vault, stats
            ),
            result=result,
        )
