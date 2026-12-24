"""Walk-forward: parameters chosen on past data only, judged on what follows.

The best parameters of a whole history were chosen knowing that history, so
their result says little about the future. A walk-forward repeats what an
investor could really have done: tune on the past few years (in sample), trade
the choice for the next period (out of sample), move on, tune again. Only the
out-of-sample periods are kept, stitched into one curve.

Two simplifications, shown with the report: every out-of-sample window starts in
cash with the equity the previous one ended with, and closing the positions held
at the end of a window costs nothing.
"""

from __future__ import annotations

import datetime as dt
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import count
from statistics import fmean

import numpy as np

from shadowdesk.analytics.metrics import Metrics, MetricsInput, compute_metrics
from shadowdesk.core.config import RunConfig
from shadowdesk.core.money import to_cents
from shadowdesk.data.calendars import sessions_in_range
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
    Scalar,
    StudyOut,
    WalkForwardOut,
    WalkForwardRequest,
    WalkForwardResult,
    WalkForwardWindow,
)
from shadowdesk.validation.service import StudyService
from shadowdesk.validation.studies import Study, StudyKind
from shadowdesk.validation.sweeps import _traded
from shadowdesk.validation.trials import TrialSource

WALK_FORWARD = "walk_forward"

MIN_OUT_OF_SAMPLE_SESSIONS = 63
"""A quarter: a shorter last window says too little about its parameters."""
MAX_WARNINGS = 50


@dataclass(frozen=True)
class Window:
    """Tune on the in-sample dates, trade the out-of-sample ones; all are sessions."""

    index: int
    in_sample_start: dt.date
    in_sample_end: dt.date
    out_of_sample_start: dt.date
    out_of_sample_end: dt.date


def _years_later(day: dt.date, years: int) -> dt.date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def windows(
    sessions: Sequence[dt.date],
    *,
    in_sample_years: int,
    out_of_sample_years: int,
    anchored: bool,
) -> list[Window]:
    """Consecutive windows, in calendar years counted from the first session.

    The step is the out-of-sample length, so the out-of-sample periods follow each
    other without gap or overlap, and every day is judged once. A rolling window
    forgets old data as it moves; an ``anchored`` one always tunes from the first
    session. The last out-of-sample period may be cut short by the end of the data,
    but not below :data:`MIN_OUT_OF_SAMPLE_SESSIONS`.
    """
    found: list[Window] = []
    if not sessions:
        return found

    def position(years: int) -> int:
        return bisect_left(sessions, _years_later(sessions[0], years))

    for index in count():
        shift = index * out_of_sample_years
        split = position(in_sample_years + shift)
        stop = position(in_sample_years + shift + out_of_sample_years)
        if stop - split < MIN_OUT_OF_SAMPLE_SESSIONS:
            break
        found.append(
            Window(
                index=index,
                in_sample_start=sessions[0 if anchored else position(shift)],
                in_sample_end=sessions[split - 1],
                out_of_sample_start=sessions[split],
                out_of_sample_end=sessions[stop - 1],
            )
        )
    return found


@dataclass
class _Curve:
    """The out-of-sample windows, one after the other, as one account."""

    config: RunConfig
    sessions: list[dt.date] = field(default_factory=list)
    equity_cents: list[int] = field(default_factory=list)
    parts: list[Metrics] = field(default_factory=list)

    @property
    def last_cents(self) -> int:
        if self.equity_cents:
            return self.equity_cents[-1]
        return to_cents(self.config.initial_capital)

    def add(self, sessions: Sequence[dt.date], equity: Sequence[int], metrics: Metrics) -> None:
        self.sessions += sessions
        self.equity_cents += equity
        self.parts.append(metrics)

    def add_cash(self, sessions: Sequence[dt.date]) -> None:
        """No position: the account earns the run's cash rate, as cash does in a run."""
        rate = self.config.execution.daily_cash_rate()
        cents = self.last_cents
        equity = []
        for _ in sessions:
            if cents > 0:
                cents += to_cents(cents / 100 * rate)
            equity.append(cents)
        self.add(sessions, equity, Metrics(sessions=len(equity), exposure_gross=0, exposure_net=0))

    def metrics(self) -> Metrics:
        """The usual metrics of the whole curve.

        Counts and exposures come from the windows. What needs the individual fills
        (hit rate, holding period, cost drag, turnover) stays empty, not 0.
        """

        def exposure(name: str) -> float | None:
            values = [getattr(part, name) for part in self.parts]
            if any(value is None for value in values):
                return None
            return float(np.average(values, weights=[part.sessions for part in self.parts]))

        whole = compute_metrics(
            MetricsInput(
                dates=self.sessions,
                equity=np.array(self.equity_cents) / 100,
                initial_capital=self.config.initial_capital,
                fills=[],
                gross_exposure=np.array([]),
                net_exposure=np.array([]),
                risk_free_daily=self.config.execution.daily_cash_rate(),
            )
        )
        return whole.model_copy(
            update={
                "exposure_gross": exposure("exposure_gross"),
                "exposure_net": exposure("exposure_net"),
                "turnover": None,
                "cost_drag": None,
                "trades": sum(part.trades for part in self.parts),
                "round_trips": sum(part.round_trips for part in self.parts),
                "open_positions": self.parts[-1].open_positions,
            }
        )


def _ran(result: EvalResult) -> bool:
    return result.error is None and result.metrics is not None


def _values(point: Point) -> str:
    return ", ".join(f"{k.replace('params.', '')} = {v}" for k, v in point.values.items())


class WalkForwardService(StudyService[WalkForwardRequest, WalkForwardResult]):
    kind = StudyKind.WALK_FORWARD
    job_kind = WALK_FORWARD
    request_model = WalkForwardRequest
    result_model = WalkForwardResult

    def _points(self, request: WalkForwardRequest, config: RunConfig) -> list[Point]:
        """The parameter sets to try: the whole grid, or ``max_points`` drawn from it."""
        return expand(
            config,
            request.axes,
            method="random",
            max_points=request.max_points,
            seed=request.seed,
        )

    def _windows(
        self, request: WalkForwardRequest, config: RunConfig
    ) -> tuple[str, list[dt.date], list[Window]]:
        """The run's calendar, its sessions and the windows on them."""
        prepared = self.deps.runs.prepare(config)
        found = windows(
            prepared.sessions,
            in_sample_years=request.in_sample_years,
            out_of_sample_years=request.out_of_sample_years,
            anchored=request.anchored,
        )
        return prepared.calendar, prepared.sessions, found

    def validate(self, request: WalkForwardRequest, config: RunConfig) -> str:
        """Refuse bad axes and a period without a window; return the label."""
        points = self._points(request, config)
        if not any(point.config is not None for point in points):
            raise RunSetupError("axes", f"no valid parameter set: {points[0].error}")
        _, _, found = self._windows(request, config)
        if not found:
            raise RunSetupError(
                "start",
                f"{config.start} to {config.end} is too short: a walk-forward needs "
                f"{request.in_sample_years} year(s) in sample and then at least "
                f"{MIN_OUT_OF_SAMPLE_SESSIONS} sessions out of sample",
            )
        axes = ", ".join(axis.path.replace("params.", "") for axis in request.axes)
        return (
            f"Walk-forward {config.strategy} on {_traded(config)}: {axes} "
            f"({len(points)} points, {len(found)} windows)"
        )

    def compute(
        self, study: Study, request: WalkForwardRequest, config: RunConfig, ctx: ProgressSink
    ) -> WalkForwardResult:
        """Tune in every in-sample window, then trade the choices one window after the other."""
        points = self._points(request, config)
        calendar, sessions, found = self._windows(request, config)
        warnings = self._remarks(study, request, config, points, sessions, found)
        for message in warnings:
            ctx.report(message, level=EventLevel.WARN)

        valid = [point for point in points if point.config is not None]
        share = len(valid) / (len(valid) + 1)  # of the work, one more run per window follows
        evaluator = Evaluator(self.deps.runs, self.deps.processes)
        ctx.report(f"In sample: {len(valid)} parameter sets in {len(found)} windows")
        by_window = self._in_sample(study, valid, found, evaluator, ctx, share)
        warnings += evaluator.warnings
        for j, point in enumerate(valid):
            errors = [row[j].error for row in by_window if row[j].error is not None]
            if errors:
                warnings.append(f"{_values(point)} failed in {len(errors)} window(s): {errors[0]}")

        ctx.report("Out of sample: trading each window's choice")
        curve = _Curve(config)
        judged: list[WalkForwardWindow] = []
        for window, row in zip(found, by_window, strict=True):
            days = sessions_in_range(calendar, window.out_of_sample_start, window.out_of_sample_end)
            before = curve.last_cents
            chosen: dict[str, Scalar] | None = None
            in_sample = out_of_sample = None
            choice = self._choose(row, request.objective)
            if choice is None:
                warnings.append(f"Window {window.index + 1}: nothing to choose, it stays in cash")
                curve.add_cash(days)
            else:
                best, in_sample = choice
                chosen = valid[best].values
                if before <= 0:
                    warnings.append(f"Window {window.index + 1}: no money left to trade")
                    curve.add_cash(days)
                else:
                    task = self._task(
                        0,
                        valid[best],
                        window.out_of_sample_start,
                        window.out_of_sample_end,
                        before,
                    )
                    step = (1 - share) / len(found)
                    lo = share + step * window.index
                    (result,) = evaluator.run(
                        [task], ctx, keep_equity=True, progress=(lo, lo + step)
                    )
                    if result.metrics is None:
                        # Without this window the curve would hide a failure.
                        raise RuntimeError(
                            f"window {window.index + 1} failed out of sample "
                            f"({_values(valid[best])}): {result.error}"
                        )
                    curve.add(result.sessions, result.equity_cents, result.metrics)
                    out_of_sample = getattr(result.metrics, request.objective)
                    warnings += [w for w in evaluator.warnings if w not in warnings]
            judged.append(
                WalkForwardWindow(
                    index=window.index,
                    in_sample_start=window.in_sample_start,
                    in_sample_end=window.in_sample_end,
                    out_of_sample_start=window.out_of_sample_start,
                    out_of_sample_end=window.out_of_sample_end,
                    chosen=chosen,
                    in_sample=in_sample,
                    out_of_sample=out_of_sample,
                    out_of_sample_return=curve.last_cents / before - 1 if before > 0 else None,
                )
            )

        metrics = curve.metrics()
        tuned = [w.in_sample for w in judged if w.in_sample is not None]
        in_sample_mean = fmean(tuned) if tuned else None
        stitched: float | None = getattr(metrics, request.objective)
        if len(warnings) > MAX_WARNINGS:
            left_out = len(warnings) - MAX_WARNINGS
            warnings = [*warnings[:MAX_WARNINGS], f"{left_out} more warnings are not shown"]
        return WalkForwardResult(
            windows=judged,
            sessions=curve.sessions,
            equity=[cents / 100 for cents in curve.equity_cents],
            metrics=metrics,
            in_sample_mean=in_sample_mean,
            out_of_sample=stitched,
            degradation=_degradation(in_sample_mean, stitched),
            warnings=warnings,
        )

    def _remarks(
        self,
        study: Study,
        request: WalkForwardRequest,
        config: RunConfig,
        points: Sequence[Point],
        sessions: Sequence[dt.date],
        found: Sequence[Window],
    ) -> list[str]:
        """What the reader has to know about the set-up, whatever the results are."""
        remarks = []
        engine = self.deps.runs.store.load(study.base_run_id).config.engine
        if engine != config.engine:
            remarks.append(
                f"The base run was made with the {engine} engine. This walk-forward used the "
                f"{config.engine} engine, so its numbers can differ from the base run's."
            )
        size = int(np.prod([len(axis.values) for axis in request.axes]))
        if len(points) < size:
            remarks.append(f"{len(points)} of the grid's {size} points were drawn at random")
        refused = [point for point in points if point.config is None]
        if refused:
            remarks.append(
                f"{len(refused)} of {len(points)} points were refused and not tried, "
                f"for example {_values(refused[0])}: {refused[0].error}"
            )
        rest = sum(day > found[-1].out_of_sample_end for day in sessions)
        if rest:
            remarks.append(f"The last {rest} sessions are too few for a window and are not used")
        return remarks

    @staticmethod
    def _task(
        key: int, point: Point, start: dt.date, end: dt.date, capital_cents: int | None = None
    ) -> EvalTask:
        """The point as a run of its own on these dates, never a slice of a longer run."""
        if point.config is None:
            raise ValueError("a refused point cannot run")
        config = point.config.model_copy(update={"start": start, "end": end})
        return EvalTask(key, config, capital_cents)

    def _in_sample(
        self,
        study: Study,
        valid: Sequence[Point],
        found: Sequence[Window],
        evaluator: Evaluator,
        ctx: ProgressSink,
        share: float,
    ) -> list[list[EvalResult]]:
        """Every parameter set in every in-sample window: one row per window."""
        tasks = [
            self._task(w.index * len(valid) + j, point, w.in_sample_start, w.in_sample_end)
            for w in found
            for j, point in enumerate(valid)
        ]
        try:
            results = evaluator.run(tasks, ctx, progress=(0.0, share))
        except EvaluationStoppedError as exc:
            # What had finished was looked at, cancelled or not.
            self._record_trials(study, valid, exc.completed)
            raise
        self._record_trials(study, valid, results)
        n = len(valid)
        return [results[i : i + n] for i in range(0, len(results), n)]

    def _record_trials(
        self, study: Study, valid: Sequence[Point], results: Sequence[EvalResult]
    ) -> None:
        """One trial per parameter set that ran, however many windows it ran in.

        Its Sharpe is the average over its in-sample windows. The windows are not
        trials of their own: they repeat one idea on other dates, and the choice is
        among parameter sets. A set that failed everywhere measured nothing.
        """
        items: list[tuple[str, float | None]] = []
        for j, point in enumerate(valid):
            ran = [r.metrics for r in results if r.key % len(valid) == j and _ran(r)]
            if ran and point.config is not None:
                sharpes = [m.sharpe for m in ran if m is not None and m.sharpe is not None]
                items.append((point.config.config_hash(), fmean(sharpes) if sharpes else None))
        self.deps.trials.record_many(
            study.research_family,
            TrialSource.WALK_FORWARD,
            study.study_id,
            items,
            post_vault=study.post_vault,
            now=self.deps.clock(),
        )

    @staticmethod
    def _choose(row: Sequence[EvalResult], objective: str) -> tuple[int, float] | None:
        """The position and value of the best objective; the first point wins a tie."""
        best: tuple[int, float] | None = None
        for j, result in enumerate(row):
            value = getattr(result.metrics, objective) if result.metrics is not None else None
            if value is not None and (best is None or value > best[1]):
                best = (j, value)
        return best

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


def _degradation(in_sample_mean: float | None, out_of_sample: float | None) -> float | None:
    """The share of the in-sample objective that survived out of sample.

    1 means nothing was lost, 0 that the edge was gone. A strategy that already
    lost money in sample has no edge to keep, so the ratio has no meaning there.
    """
    if in_sample_mean is None or out_of_sample is None or in_sample_mean <= 0:
        return None
    return out_of_sample / in_sample_mean
