"""One configuration on a shared panel: the same code inline and in a pool process.

Pool processes import this module to start, so it stays light: no job handlers,
no services, no run or data service.
"""

from __future__ import annotations

import datetime as dt
import signal
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from multiprocessing.synchronize import Event

from pydantic import BaseModel

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.core.config import RunConfig
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.money import to_cents
from shadowdesk.engines.base import EngineRequest, RunStoppedError
from shadowdesk.jobs.parent_watch import start_parent_watch
from shadowdesk.log import get_logger
from shadowdesk.strategies.sdk import Strategy

log = get_logger(__name__)

TRIMMED_PANELS = 4
"""Trimmed panels kept per process: each one caches its own symbol subsets."""


@dataclass(frozen=True)
class EvalTask:
    """A configuration to run; ``initial_capital_cents`` overrides its start capital."""

    key: int
    config: RunConfig
    initial_capital_cents: int | None = None


@dataclass(frozen=True)
class EvalResult:
    """What a configuration did: its metrics, or ``error`` saying why it has none."""

    key: int
    config_hash: str
    metrics: Metrics | None
    sessions: list[dt.date]
    equity_cents: list[int]
    error: str | None


@dataclass(frozen=True)
class SimulationJob:
    """A prepared configuration, picklable, pointing at its symbol group's panel."""

    key: int
    group: int
    config: RunConfig
    """Resolved, exactly as a stored run would record it."""
    strategy: Strategy
    params: BaseModel
    warmup_start: dt.date
    first: dt.date
    last: dt.date
    capital_cents: int | None
    keep_equity: bool


class PanelCache:
    """Group panels cut to each job's own warm-up start (least recently used out)."""

    def __init__(self, panels: Mapping[int, MarketPanel]) -> None:
        self.panels = panels
        self._trimmed: dict[tuple[int, int], MarketPanel] = {}

    def get(self, group: int, warmup_start: dt.date) -> MarketPanel:
        panel = self.panels[group]
        key = (group, panel.session_index(warmup_start))
        trimmed = self._trimmed.pop(key, None)
        if trimmed is None:
            trimmed = panel.starting_at(key[1])
        self._trimmed[key] = trimmed
        for oldest in list(self._trimmed)[:-TRIMMED_PANELS]:
            del self._trimmed[oldest]
        return trimmed


def simulate(
    job: SimulationJob, panels: PanelCache, should_stop: Callable[[], bool]
) -> tuple[EvalResult, list[str]]:
    """Run one job on the reference engine and measure it, without a benchmark.

    Returns the result and the engine's warnings. A failure belongs to this
    configuration alone and becomes its ``error``; a stop request is raised.
    """
    from shadowdesk.engines.reference import ReferenceEngine
    from shadowdesk.runs.metrics import run_metrics

    if should_stop():
        raise RunStoppedError
    config = job.config
    config_hash = config.config_hash()
    try:
        panel = panels.get(job.group, job.warmup_start)
        capital = job.capital_cents
        if capital is None:
            capital = to_cents(config.initial_capital)
        result = ReferenceEngine().run(
            EngineRequest(
                panel=panel,
                strategy=job.strategy,
                params=job.params,
                execution=config.execution,
                price_basis=config.price_basis,
                initial_capital_cents=capital,
                start_index=panel.session_index(job.first),
                end_index=panel.session_index(job.last),
                should_stop=should_stop,
            )
        )
        if job.capital_cents is not None:
            # returns are measured from the capital the engine really started with
            config = config.model_copy(update={"initial_capital": capital / 100})
        metrics = run_metrics(result, config, None)
    except RunStoppedError:
        raise
    except Exception as exc:
        log.error("evaluation_failed", config_hash=config_hash, exc_info=exc)
        error = f"{type(exc).__name__}: {exc}"
        return EvalResult(job.key, config_hash, None, [], [], error), []
    out = EvalResult(job.key, config_hash, metrics, [], [], None)
    if job.keep_equity:
        out = replace(
            out, sessions=result.sessions, equity_cents=[p.equity_cents for p in result.equity]
        )
    return out, result.warnings


# --------------------------------------------------------------------- pool processes

_panels: PanelCache | None = None
_stop: Event | None = None


def initialize(panels: Mapping[int, MarketPanel], stop: Event) -> None:
    """Runs once in each pool process."""
    global _panels, _stop
    # Ctrl+C reaches the whole console group; only the parent decides when to stop.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    start_parent_watch()
    _panels, _stop = PanelCache(panels), stop


def run_in_pool(job: SimulationJob) -> tuple[EvalResult, list[str]]:
    if _panels is None or _stop is None:
        raise RuntimeError("the pool process was not initialised")
    return simulate(job, _panels, _stop.is_set)
