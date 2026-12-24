"""Parameter sweeps: the same run with other parameter values.

A good configuration surrounded by bad ones is luck; a plateau of good ones is
more likely an effect. Every point that ran is a trial of the research family,
whether or not anyone likes its result: trying it was a chance to get lucky.
"""

from __future__ import annotations

from collections.abc import Sequence

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.core.config import RunConfig
from shadowdesk.jobs.models import EventLevel, ProgressSink
from shadowdesk.runs.service import RunSetupError
from shadowdesk.validation.axes import Point, expand
from shadowdesk.validation.evaluate import (
    EvalResult,
    EvalTask,
    EvaluationStoppedError,
    Evaluator,
)
from shadowdesk.validation.models import (
    StudyOut,
    SweepOut,
    SweepPoint,
    SweepRequest,
    SweepResult,
)
from shadowdesk.validation.service import StudyService
from shadowdesk.validation.studies import Study, StudyKind
from shadowdesk.validation.trials import TrialSource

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


def _expand(request: SweepRequest, config: RunConfig) -> list[Point]:
    """The points of the request; the same for the same request, random draws included."""
    return expand(
        config,
        request.axes,
        method=request.method,
        max_points=request.max_points,
        seed=request.seed,
    )


def _traded(config: RunConfig) -> str:
    """What the sweep trades, short enough for a label."""
    if config.sleeves:
        return f"{len(config.sleeves)} sleeves"
    if config.universe is not None:
        return config.universe
    symbols = config.symbols or []
    return ", ".join(symbols) if len(symbols) <= 3 else f"{len(symbols)} symbols"


def _stored(point: Point, result: EvalResult | None) -> StoredPoint:
    """A grid point as saved: what it measured, or why it has no measurement."""
    metrics = (result.metrics if result else None) or Metrics()
    return StoredPoint(
        index=point.index,
        values=point.values,
        config_hash=result.config_hash if result else "",
        sharpe=metrics.sharpe,
        cagr=metrics.cagr,
        calmar=metrics.calmar,
        max_drawdown=metrics.max_drawdown,
        volatility=metrics.volatility,
        turnover=metrics.turnover,
        psr=metrics.psr,
        trades=metrics.trades,
        error=result.error if result else point.error,
        sessions=metrics.sessions,
        skewness=metrics.skewness,
        kurtosis=metrics.kurtosis,
    )


class SweepService(StudyService[SweepRequest, SweepResult]):
    kind = StudyKind.SWEEP
    job_kind = SWEEP
    request_model = SweepRequest
    result_model = StoredSweepResult

    def validate(self, request: SweepRequest, config: RunConfig) -> str:
        """Refuse bad axes and a sweep with nothing to compare; return the label."""
        points = _expand(request, config)
        valid = sum(point.config is not None for point in points)
        if valid < 2:
            reason = next((point.error for point in points if point.error), None)
            raise RunSetupError(
                "axes",
                f"a sweep needs at least 2 valid points, these axes give {valid}"
                + (f": {reason}" if reason else ""),
            )
        axes = ", ".join(axis.path.replace("params.", "") for axis in request.axes)
        return f"Sweep {config.strategy} on {_traded(config)}: {axes} ({len(points)} points)"

    def compute(
        self, study: Study, request: SweepRequest, config: RunConfig, ctx: ProgressSink
    ) -> StoredSweepResult:
        """Evaluate every valid point, count those that ran as trials, keep grid order."""
        points = _expand(request, config)
        tasks = [EvalTask(p.index, p.config) for p in points if p.config is not None]
        warnings: list[str] = []
        engine = self.deps.runs.store.load(study.base_run_id).config.engine
        if engine != config.engine:
            warnings.append(
                f"The base run was made with the {engine} engine. This sweep used the "
                f"{config.engine} engine, so its numbers can differ from the base run's."
            )
            ctx.report(warnings[0], level=EventLevel.WARN)
        evaluator = Evaluator(self.deps.runs, self.deps.processes)
        try:
            results = evaluator.run(tasks, ctx)
        except EvaluationStoppedError as exc:
            # What had finished was looked at, cancelled or not.
            self._record_trials(study, exc.completed)
            raise
        self._record_trials(study, results)
        by_index = {result.key: result for result in results}
        return StoredSweepResult(
            axes=request.axes,
            points=[_stored(point, by_index.get(point.index)) for point in points],
            warnings=warnings + evaluator.warnings,
        )

    def _record_trials(self, study: Study, results: Sequence[EvalResult]) -> None:
        """One trial per configuration that ran, with or without a Sharpe ratio.

        A configuration that failed measured nothing, so it could not have been picked.
        """
        self.deps.trials.record_many(
            study.research_family,
            TrialSource.SWEEP,
            study.study_id,
            [
                (r.config_hash, r.metrics.sharpe)
                for r in results
                if r.error is None and r.metrics is not None
            ],
            post_vault=study.post_vault,
            now=self.deps.clock(),
        )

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
