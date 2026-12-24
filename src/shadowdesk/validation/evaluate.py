"""Many configurations on one shared price panel, with the results of normal runs.

A study asks for hundreds of configurations that differ in a few parameters.
Loading the data, hashing it, running a benchmark and storing a run for each
would take most of the time, so the evaluator prepares each configuration as a
run would, loads one panel per symbol group and keeps only what it measured.
Few configurations run in this process; a long study moves to a small pool.
"""

from __future__ import annotations

import multiprocessing
import os
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from contextlib import contextmanager
from dataclasses import dataclass, field

from shadowdesk.core.dataview import MarketPanel
from shadowdesk.engines.base import RunStoppedError
from shadowdesk.jobs.models import EventLevel, ProgressSink
from shadowdesk.runs.service import PreparedRun, RunService, RunSetupError
from shadowdesk.validation.grid_worker import (
    EvalResult,
    EvalTask,
    PanelCache,
    SimulationJob,
    initialize,
    run_in_pool,
    simulate,
)

__all__ = ["EvalResult", "EvalTask", "EvaluationStoppedError", "Evaluator"]

POOL_THRESHOLD_S = 20.0
"""The pool starts only if the rest would take longer than this inline: it costs seconds."""
POLL_S = 0.25
MAX_ENGINE_WARNINGS = 10
THREAD_LIMITS = ("POLARS_MAX_THREADS",)
"""Set to 1 in pool processes, to save memory. Not OpenBLAS: its thread count changes the
last digits of a GARCH fit, and then trades, so a pool result would not be the run's own."""


class EvaluationStoppedError(RunStoppedError):
    """Cancelled. ``completed`` holds what had finished: it was looked at, so it counts."""

    def __init__(self, completed: list[EvalResult]) -> None:
        super().__init__("the evaluation was cancelled")
        self.completed = completed


@contextmanager
def _limited_children() -> Iterator[None]:
    """Apply :data:`THREAD_LIMITS` to the processes started meanwhile."""
    before = {name: os.environ.get(name) for name in THREAD_LIMITS}
    os.environ.update(dict.fromkeys(THREAD_LIMITS, "1"))
    try:
        yield
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


@dataclass
class _Batch:
    """The state of one :meth:`Evaluator.run`."""

    ctx: ProgressSink
    bounds: tuple[float, float]
    results: list[EvalResult | None]
    jobs: dict[int, SimulationJob] = field(default_factory=dict)
    """Jobs still to run, by the task's position."""

    def finished(self) -> list[EvalResult]:
        return [r for r in self.results if r is not None]

    def check_cancel(self) -> None:
        if self.ctx.cancel_requested:
            raise EvaluationStoppedError(self.finished())

    def progress(self) -> None:
        done, total = len(self.finished()), len(self.results)
        lo, hi = self.bounds
        self.ctx.progress(lo + (hi - lo) * done / total, f"{done} of {total} configurations")


class Evaluator:
    def __init__(self, runs: RunService, processes: int) -> None:
        self.runs = runs
        self.processes = processes
        self.warnings: list[str] = []
        self._engine_warnings: set[str] = set()

    def run(
        self,
        tasks: Sequence[EvalTask],
        ctx: ProgressSink,
        *,
        keep_equity: bool = False,
        progress: tuple[float, float] = (0.0, 1.0),
    ) -> list[EvalResult]:
        """Evaluate every task on the reference engine; results come in task order.

        A task that cannot run gets an ``error`` and the others continue.
        """
        if any(t.config.engine != "reference" for t in tasks):
            raise ValueError("studies are evaluated on the reference engine only")
        self.warnings = []
        self._engine_warnings = set()
        batch = _Batch(ctx, progress, [None] * len(tasks))
        panels = self._prepare(tasks, batch, keep_equity)
        self._run_inline(batch, PanelCache(panels))
        if batch.jobs:
            self._run_pool(batch, panels)
        return batch.finished()

    def _warn(self, message: str, ctx: ProgressSink) -> None:
        """A data warning: kept and logged once, however many configurations share it."""
        if message not in self.warnings:
            self.warnings.append(message)
            ctx.report(message, level=EventLevel.WARN)

    def _prepare(
        self, tasks: Sequence[EvalTask], batch: _Batch, keep_equity: bool
    ) -> dict[int, MarketPanel]:
        """Turn tasks into jobs and load one panel per symbol group, spanning them all."""
        ctx = batch.ctx
        groups: dict[tuple[str, tuple[str, ...]], list[PreparedRun]] = {}
        numbers: dict[tuple[str, tuple[str, ...]], int] = {}
        for position, task in enumerate(tasks):
            batch.check_cancel()
            try:
                prepared = self.runs.prepare(task.config)
            except RunSetupError as exc:
                batch.results[position] = EvalResult(
                    task.key, task.config.config_hash(), None, [], [], exc.message
                )
                continue
            for message in prepared.warnings:
                self._warn(message, ctx)
            for item in prepared.excluded:
                self._warn(f"{item.symbol} excluded: {item.reason}", ctx)
            key = (prepared.calendar, tuple(prepared.symbols))
            groups.setdefault(key, []).append(prepared)
            batch.jobs[position] = SimulationJob(
                key=task.key,
                group=numbers.setdefault(key, len(numbers)),
                config=prepared.config,
                strategy=prepared.strategy,
                params=prepared.params,
                warmup_start=prepared.warmup_start,
                first=prepared.sessions[0],
                last=prepared.sessions[-1],
                capital_cents=task.initial_capital_cents,
                keep_equity=keep_equity,
            )

        panels: dict[int, MarketPanel] = {}
        for key, members in groups.items():
            batch.check_cancel()
            calendar, symbols = key
            panel = self.runs.load_panel(
                list(symbols),
                calendar,
                min(p.warmup_start for p in members),
                max(p.sessions[-1] for p in members),
            )
            panels[numbers[key]] = panel
            data_warnings = [f"{n.symbol}: {n.message}" for n in panel.notes]
            start = panel.session_index(min(p.sessions[0] for p in members))
            self.runs._coverage_warnings(panel, start, data_warnings)
            for message in data_warnings:
                self._warn(message, ctx)
        return panels

    def _record(self, batch: _Batch, position: int, outcome: tuple[EvalResult, list[str]]) -> None:
        result, warnings = outcome
        batch.results[position] = result
        for message in warnings:
            if len(self._engine_warnings) >= MAX_ENGINE_WARNINGS:
                break
            if message not in self.warnings:
                self._engine_warnings.add(message)
                self.warnings.append(message)

    def _run_inline(self, batch: _Batch, panels: PanelCache) -> None:
        """Run jobs here until done, or until the rest is long enough to pay for a pool."""
        ctx = batch.ctx
        seconds = 0.0
        sessions = 0
        lengths = {
            position: _sessions_between(panels.panels[job.group], job)
            for position, job in batch.jobs.items()
        }
        for position in list(batch.jobs):
            batch.check_cancel()
            job = batch.jobs.pop(position)
            started = time.perf_counter()
            try:
                outcome = simulate(job, panels, lambda: ctx.cancel_requested)
            except RunStoppedError as exc:
                raise EvaluationStoppedError(batch.finished()) from exc
            seconds += time.perf_counter() - started
            sessions += lengths[position]
            self._record(batch, position, outcome)
            batch.progress()
            remaining = sum(lengths[p] for p in batch.jobs)
            if (
                self.processes >= 2
                and len(batch.jobs) >= 2
                and seconds / sessions * remaining > POOL_THRESHOLD_S
            ):
                return

    def _run_pool(self, batch: _Batch, panels: dict[int, MarketPanel]) -> None:
        spawn = multiprocessing.get_context("spawn")
        stop = spawn.Event()
        futures: dict[Future[tuple[EvalResult, list[str]]], int] = {}
        pool: ProcessPoolExecutor | None = None
        try:
            # pool processes start on demand, at submit
            with _limited_children():
                pool = ProcessPoolExecutor(
                    max_workers=min(self.processes, len(batch.jobs)),
                    mp_context=spawn,
                    initializer=initialize,
                    initargs=(panels, stop),
                )
                for position, job in batch.jobs.items():
                    batch.check_cancel()
                    futures[pool.submit(run_in_pool, job)] = position
            pending = set(futures)
            while pending:
                done, pending = wait(pending, timeout=POLL_S, return_when=FIRST_COMPLETED)
                for future in done:
                    self._record(batch, futures[future], future.result())
                if done:
                    batch.progress()
                if pending:
                    batch.check_cancel()
        except EvaluationStoppedError:
            stop.set()
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
            for future, position in futures.items():
                if future.done() and not future.cancelled() and future.exception() is None:
                    self._record(batch, position, future.result())
            raise EvaluationStoppedError(batch.finished()) from None
        except BrokenProcessPool as exc:
            raise RuntimeError(
                "a worker process of this study ended unexpectedly, probably for lack of "
                f"memory: {exc}"
            ) from exc
        finally:
            stop.set()
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)


def _sessions_between(panel: MarketPanel, job: SimulationJob) -> int:
    """Sessions the job simulates: what its running time grows with."""
    return panel.session_index(job.last) - panel.session_index(job.first) + 1
