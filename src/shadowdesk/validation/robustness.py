"""Robustness of one run: how much of it depends on luck, costs and the start date.

A backtest is one history, paid for with assumed costs and begun on one day.
Three questions separate an effect from an accident of that setting:

- Luck: had the same days come in another order, how far would the metrics have
  moved? Answered by the block bootstrap of the run's own daily returns.
- Costs: does the result survive frictions two or three times higher than
  assumed, and how much of it do they take at all (the zero-cost case)?
- Start date: a strategy that rebalances on a schedule, or waits for a signal,
  can owe much to the day it began. Starting a few sessions later shows that
  timing luck.

The three are computed apart: one that fails leaves a warning and the others.
Nothing is selected from these variations, so none of them is a trial.
"""

from __future__ import annotations

import datetime as dt
from bisect import bisect_left
from collections.abc import Callable

import numpy as np
import structlog
from pydantic import ValidationError

from shadowdesk.analytics.metrics import daily_returns
from shadowdesk.core.config import RunConfig
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.money import to_cents
from shadowdesk.engines.base import RunStoppedError
from shadowdesk.jobs.models import EventLevel, JobCancelledError, ProgressSink
from shadowdesk.runs.models import RunRecord
from shadowdesk.validation.bootstrap import MIN_RETURNS, _path_metrics, bootstrap_intervals
from shadowdesk.validation.evaluate import EvalResult, EvalTask, Evaluator
from shadowdesk.validation.models import (
    BootstrapResult,
    RobustnessOut,
    RobustnessRequest,
    RobustnessResult,
    SensitivityPoint,
    StudyOut,
)
from shadowdesk.validation.service import StudyService
from shadowdesk.validation.studies import Study, StudyKind
from shadowdesk.validation.sweeps import _traded

ROBUSTNESS = "robustness"

COST_FACTORS = (0, 1, 2, 3)
COST_FIELDS = (
    "commission_bps",
    "commission_min",
    "half_spread_bps",
    "impact_k",
    "borrow_cost_bps_per_year",
    "margin_spread_bps_per_year",
)
"""What trading and borrowing cost. The interest earned on cash is not a cost."""
START_SHIFTS = tuple(range(0, 61, 5))
MIN_COMMON_SESSIONS = 120
"""About half a year: a shorter common period says too little about the start date."""

log = structlog.get_logger(__name__)


def _part[T](
    ctx: ProgressSink, warnings: list[str], name: str, work: Callable[[], T], empty: T
) -> T:
    """One part of the analysis; its failure is a warning, a cancel still ends the job."""
    if ctx.cancel_requested:
        raise JobCancelledError
    try:
        return work()
    except (RunStoppedError, JobCancelledError):
        raise
    except Exception as exc:
        log.error("robustness_part_failed", part=name, exc_info=exc)
        message = f"{name} could not be computed: {exc}"
        warnings.append(message)
        ctx.report(message, level=EventLevel.WARN)
        return empty


def _scaled(config: RunConfig, factor: int) -> RunConfig:
    """The run with every trading and borrowing cost times ``factor``.

    The result is validated: a cost above what the model accepts raises.
    """
    if factor == 1:
        return config
    costs = config.execution.model_dump()
    costs.update({name: costs[name] * factor for name in COST_FIELDS})
    return config.model_copy(update={"execution": ExecutionConfig.model_validate(costs)})


def _point(
    start: dt.date,
    *,
    factor: int | None = None,
    shift: int | None = None,
    sharpe: float | None = None,
    cagr: float | None = None,
    max_drawdown: float | None = None,
    error: str | None = None,
) -> SensitivityPoint:
    return SensitivityPoint(
        factor=factor,
        shift=shift,
        start=start,
        sharpe=sharpe,
        cagr=cagr,
        max_drawdown=max_drawdown,
        error=error,
    )


def _cost_point(start: dt.date, factor: int, result: EvalResult) -> SensitivityPoint:
    if result.metrics is None:
        return _point(start, factor=factor, error=result.error)
    return _point(
        start,
        factor=factor,
        sharpe=result.metrics.sharpe,
        cagr=result.metrics.cagr,
        max_drawdown=result.metrics.max_drawdown,
    )


def _start_point(
    config: RunConfig, start: dt.date, shift: int, result: EvalResult, common_start: dt.date
) -> SensitivityPoint:
    """A later start, measured only on the days every start date has in common.

    Metrics over periods of different length or content would mix the effect of
    the start date with that of the market days left out. The first common
    return is against the equity of the session before, which for the latest
    start is its initial capital.
    """
    if result.metrics is None:
        return _point(start, shift=shift, error=result.error)
    equity = np.array(result.equity_cents) / 100
    if (equity <= 0).any():
        return _point(start, shift=shift, error="the account lost everything")
    returns = daily_returns(equity, config.initial_capital)
    common = returns[bisect_left(result.sessions, common_start) :]
    cagr, sharpe, drawdown = _path_metrics(common, config.execution.daily_cash_rate())
    return _point(start, shift=shift, sharpe=sharpe, cagr=cagr, max_drawdown=drawdown)


class RobustnessService(StudyService[RobustnessRequest, RobustnessResult]):
    kind = StudyKind.ROBUSTNESS
    job_kind = ROBUSTNESS
    request_model = RobustnessRequest
    result_model = RobustnessResult

    def validate(self, request: RobustnessRequest, config: RunConfig) -> str:
        """Every stored run can be analysed; a part it is too short for says so."""
        return f"Robustness of {config.strategy} on {_traded(config)}"

    def compute(
        self, study: Study, request: RobustnessRequest, config: RunConfig, ctx: ProgressSink
    ) -> RobustnessResult:
        """Bootstrap the stored run, then run it again with other costs and start dates."""
        record = self.deps.runs.store.load(study.base_run_id)
        evaluator = Evaluator(self.deps.runs, self.deps.processes)
        warnings: list[str] = []
        engine = record.config.engine
        if engine != config.engine:
            warnings.append(
                f"The base run was made with the {engine} engine. This analysis used the "
                f"{config.engine} engine, so its cost and start-date figures can differ from "
                "the base run's."
            )
            ctx.report(warnings[0], level=EventLevel.WARN)

        bootstrap = _part(
            ctx,
            warnings,
            "The bootstrap",
            lambda: self._bootstrap(record, request, config, warnings),
            None,
        )
        ctx.progress(0.1, "Running with other costs")
        no_costs: tuple[list[SensitivityPoint], EvalResult | None] = ([], None)
        costs, rerun = _part(
            ctx,
            warnings,
            "The cost sensitivity",
            lambda: self._costs(config, evaluator, ctx, warnings),
            no_costs,
        )
        _part(
            ctx,
            warnings,
            "The comparison with the stored run",
            lambda: self._compare(record, rerun, warnings),
            None,
        )
        no_starts: tuple[list[SensitivityPoint], dt.date | None] = ([], None)
        starts, common_start = _part(
            ctx,
            warnings,
            "The start-date sensitivity",
            lambda: self._starts(config, evaluator, ctx, warnings),
            no_starts,
        )
        return RobustnessResult(
            bootstrap=bootstrap,
            costs=costs,
            starts=starts,
            common_start=common_start,
            warnings=warnings,
        )

    def _bootstrap(
        self,
        record: RunRecord,
        request: RobustnessRequest,
        config: RunConfig,
        warnings: list[str],
    ) -> BootstrapResult | None:
        """Intervals from the stored run's own returns, whatever engine made it."""
        table = self.deps.runs.store.table(record.run_id, "equity")
        equity = table["equity"].to_numpy()
        with np.errstate(divide="ignore", invalid="ignore"):
            returns = daily_returns(equity, record.initial_capital)
        result = bootstrap_intervals(
            returns,
            risk_free_daily=config.execution.daily_cash_rate(),
            paths=request.paths,
            seed=config.seed,
        )
        if result is None:
            if len(returns) < MIN_RETURNS:
                why = f"the run has {len(returns)} sessions, at least {MIN_RETURNS} are needed"
            elif not np.isfinite(returns).all():
                why = "the account lost everything"
            else:
                why = "the run's daily returns never change (a flat account)"
            warnings.append(f"No bootstrap intervals: {why}")
        return result

    def _evaluate(
        self,
        evaluator: Evaluator,
        tasks: list[EvalTask],
        ctx: ProgressSink,
        warnings: list[str],
        progress: tuple[float, float],
    ) -> dict[int, EvalResult]:
        """Results by task key, with the evaluator's warnings kept even if it fails."""
        try:
            results = evaluator.run(tasks, ctx, keep_equity=True, progress=progress)
        finally:
            warnings.extend([w for w in evaluator.warnings if w not in warnings])
        return {result.key: result for result in results}

    def _costs(
        self, config: RunConfig, evaluator: Evaluator, ctx: ProgressSink, warnings: list[str]
    ) -> tuple[list[SensitivityPoint], EvalResult]:
        """The run at each multiple of its costs, and the result at the costs as they are."""
        if all(getattr(config.execution, name) == 0 for name in COST_FIELDS):
            warnings.append("The run has no costs, so multiplying them changes nothing")
        start = self.deps.runs.prepare(config).sessions[0]
        tasks: list[EvalTask] = []
        refused: dict[int, str] = {}
        for factor in COST_FACTORS:
            try:
                tasks.append(EvalTask(factor, _scaled(config, factor)))
            except ValidationError as exc:
                error = exc.errors()[0]
                refused[factor] = (
                    f"{factor} times the costs is not allowed: {error['loc'][0]}: {error['msg']}"
                )
        results = self._evaluate(evaluator, tasks, ctx, warnings, (0.1, 0.3))
        points = [
            _point(start, factor=factor, error=refused[factor])
            if factor in refused
            else _cost_point(start, factor, results[factor])
            for factor in COST_FACTORS
        ]
        return points, results[1]

    def _compare(self, record: RunRecord, rerun: EvalResult | None, warnings: list[str]) -> None:
        """Say when running the stored config again does not give the stored run.

        Only then are the cost and start-date figures variations of the run the
        reader is looking at. Another engine is a reason of its own, told already.
        """
        ran = rerun is not None and rerun.metrics is not None
        if rerun is not None and ran:
            stored = self.deps.runs.store.table(record.run_id, "equity")["equity"]
            if rerun.equity_cents == [to_cents(value) for value in stored]:
                return
        if self.deps.runs.snapshot_changed(record):
            warnings.append(
                "The stored data changed since this run was made, so the cost and start-date "
                "figures differ from the run shown above"
            )
        elif ran and record.config.engine == "reference":
            warnings.append(
                "Running this run again differs slightly from it, although the data are the "
                "same. This can happen for GARCH volatility on a computer with another number "
                "of cores"
            )

    def _starts(
        self, config: RunConfig, evaluator: Evaluator, ctx: ProgressSink, warnings: list[str]
    ) -> tuple[list[SensitivityPoint], dt.date | None]:
        """The run begun 0 to 60 sessions later, all ending on the same day."""
        sessions = self.deps.runs.prepare(config).sessions
        common = len(sessions) - START_SHIFTS[-1]
        if common < MIN_COMMON_SESSIONS:
            warnings.append(
                f"Start dates were not compared: {max(common, 0)} sessions are common to all "
                f"of them, at least {MIN_COMMON_SESSIONS} are needed"
            )
            return [], None
        common_start = sessions[START_SHIFTS[-1]]
        tasks = [
            EvalTask(shift, config.model_copy(update={"start": sessions[shift]}))
            for shift in START_SHIFTS
        ]
        results = self._evaluate(evaluator, tasks, ctx, warnings, (0.3, 1.0))
        points = [
            _start_point(config, sessions[shift], shift, results[shift], common_start)
            for shift in START_SHIFTS
        ]
        return points, common_start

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
