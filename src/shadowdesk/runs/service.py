"""Backtest orchestration: from a :class:`RunConfig` to a stored, explained result.

Steps of a run:

1. Resolve the strategy, its parameters and the symbols (a pinned universe
   version or an explicit list).
2. Exclude symbols without data, and symbols whose data-quality report has
   errors unless the user acknowledged them. Every exclusion is
   recorded on the run, never silent.
3. Load raw bars and actions up to the end date, with enough earlier sessions
   for the strategy's warm-up, and build the point-in-time panel.
4. Run the engine, then the buy-and-hold benchmark through the same engine,
   costs and price basis.
5. Compute metrics, count the trial, hash the data snapshot, store everything.
"""

from __future__ import annotations

import datetime as dt
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import polars as pl
from pydantic import BaseModel

from shadowdesk import __version__
from shadowdesk.analytics.metrics import (
    DividendCash,
    Metrics,
    MetricsInput,
    SplitAdjustment,
    compute_metrics,
)
from shadowdesk.core.config import RunConfig
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.ledger import BORROW_COST, DIVIDENDS, FEES, INTEREST, SLIPPAGE
from shadowdesk.core.money import to_cents
from shadowdesk.core.types import FillTiming
from shadowdesk.data.calendars import calendar_for_symbol, previous_session, sessions_in_range
from shadowdesk.data.quality import CheckStatus
from shadowdesk.data.schema import ActionType, PriceBasis
from shadowdesk.data.service import DataService
from shadowdesk.engines.base import EngineRequest, RunResult, RunStoppedError
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.jobs.models import EventLevel, JobCancelledError, ProgressSink
from shadowdesk.runs.models import (
    BenchmarkResult,
    CostTotals,
    ExcludedSymbol,
    RunAssumptions,
    RunRecord,
    RunStatus,
    UniverseUsed,
)
from shadowdesk.runs.store import RunStore, result_frames
from shadowdesk.strategies.sdk import (
    InvalidParamsError,
    Strategy,
    UnknownStrategyError,
    get_strategy,
    parse_params,
)

Clock = Callable[[], dt.datetime]


class RunSetupError(ValueError):
    """A run request that cannot be executed; ``field`` names the culprit for the form."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


@dataclass(slots=True)
class PreparedRun:
    config: RunConfig
    strategy: Strategy
    params: BaseModel
    universe: UniverseUsed | None
    symbols: list[str]
    excluded: list[ExcludedSymbol]
    calendar: str
    sessions: list[dt.date]
    warmup_start: dt.date
    warmup_sessions: int
    warnings: list[str] = field(default_factory=list)


def _assumptions(config: RunConfig, trial_count: int) -> RunAssumptions:
    ex = config.execution
    timing_label = (
        "next open (decide after the close, fill at the next open)"
        if ex.fill_timing is FillTiming.NEXT_OPEN
        else "same close (optimistic: fills at the decision price)"
    )
    return RunAssumptions(
        engine=config.engine,
        price_basis=config.price_basis,
        fill_timing=ex.fill_timing,
        fill_timing_label=timing_label,
        commission=f"max({ex.commission_min:g}, {ex.commission_bps:g} bps x notional)",
        slippage=f"{ex.half_spread_bps:g} bps half-spread"
        + (f" + impact k={ex.impact_k:g}" if ex.impact_k else ", impact off"),
        frictionless=ex.frictionless,
        rebalance_band=ex.rebalance_band,
        fractional_shares=ex.fractional_shares,
        shorting=(
            f"allowed, borrow {ex.borrow_cost_bps_per_year:g} bps/yr" if ex.allow_short else "off"
        ),
        gross_cap=ex.gross_cap,
        risk_free=(
            f"constant {ex.cash_rate_annual:.2%}/yr on cash" if ex.cash_rate_annual else "none (0%)"
        ),
        trial_count=trial_count,
        research_family=config.research_family,
    )


def _new_run_id(now: dt.datetime) -> str:
    return f"r-{now:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


class RunService:
    def __init__(
        self,
        *,
        data: DataService,
        store: RunStore,
        default_execution: Callable[[], ExecutionConfig],
        clock: Clock,
    ) -> None:
        self.data = data
        self.store = store
        self.default_execution = default_execution
        self.clock = clock

    # ------------------------------------------------------------- preparation

    def prepare(self, config: RunConfig) -> PreparedRun:
        """Validate a config against the registry and the stored data; fast, no engine."""
        try:
            strategy = get_strategy(config.strategy)
        except UnknownStrategyError as exc:
            raise RunSetupError("strategy", f"unknown strategy {config.strategy!r}") from exc
        try:
            params = parse_params(strategy, config.params)
        except InvalidParamsError as exc:
            raise RunSetupError("params", str(exc)) from exc

        universe: UniverseUsed | None = None
        if config.universe is not None:
            try:
                u = self.data.universes.get(config.universe, config.universe_version)
            except KeyError as exc:
                raise RunSetupError("universe", str(exc.args[0])) from exc
            universe = UniverseUsed(name=u.name, version=u.version)
            requested = list(u.symbols)
            config = config.model_copy(update={"universe_version": u.version})
        else:
            requested = list(config.symbols or [])
        # A config resolved to its exact inputs, so the stored hash identifies them.
        params_dump = params.model_dump(mode="json")
        config = config.model_copy(update={"params": params_dump})

        calendars = {calendar_for_symbol(s) for s in requested}
        if len(calendars) != 1:
            raise RunSetupError(
                "symbols", f"symbols span several calendars ({', '.join(sorted(calendars))})"
            )
        calendar = calendars.pop()

        reports = {r.symbol: r for r in self.data.quality_reports()}
        symbols: list[str] = []
        excluded: list[ExcludedSymbol] = []
        warnings: list[str] = []
        for symbol in requested:
            if self.data.store.primary_provider(symbol) is None:
                excluded.append(ExcludedSymbol(symbol=symbol, reason="no stored data"))
                continue
            report = reports.get(symbol)
            if report is not None and report.status is CheckStatus.ERROR:
                failed = ", ".join(c.name for c in report.checks if c.status is CheckStatus.ERROR)
                if symbol in config.acknowledged_quality_errors:
                    warnings.append(f"{symbol}: quality errors acknowledged and kept ({failed})")
                else:
                    excluded.append(
                        ExcludedSymbol(symbol=symbol, reason=f"data-quality errors: {failed}")
                    )
                    continue
            symbols.append(symbol)
        if not symbols:
            raise RunSetupError("symbols", "no symbol has usable data: ingest them first")

        sessions = sessions_in_range(calendar, config.start, config.end)
        if not sessions:
            raise RunSetupError("start", "no trading session between start and end")
        warmup = strategy.warmup_sessions(params)
        warmup_start = sessions[0]
        if warmup > 0:
            try:
                warmup_start = previous_session(calendar, sessions[0], warmup)
            except ValueError:
                warnings.append("Warm-up history starts at the calendar's first session")
                warmup_start = sessions_in_range(calendar, dt.date(1990, 1, 2), sessions[0])[0]
        return PreparedRun(
            config=config,
            strategy=strategy,
            params=params,
            universe=universe,
            symbols=symbols,
            excluded=excluded,
            calendar=calendar,
            sessions=sessions,
            warmup_start=warmup_start,
            warmup_sessions=warmup,
            warnings=warnings,
        )

    # ------------------------------------------------------------- execution

    def _panel(
        self, symbols: list[str], calendar: str, first: dt.date, last: dt.date
    ) -> MarketPanel:
        bars: dict[str, pl.DataFrame] = {}
        actions: dict[str, pl.DataFrame] = {}
        for symbol in symbols:
            result = self.data.store.get_bars(symbol, end=last, basis=PriceBasis.RAW_WITH_ACTIONS)
            bars[symbol] = result.bars
            actions[symbol] = result.actions
        return MarketPanel.from_frames(bars, actions, sessions_in_range(calendar, first, last))

    def execute(
        self,
        prepared: PreparedRun,
        ctx: ProgressSink | None = None,
    ) -> RunRecord:
        """Run the engine and the benchmark, compute metrics and store the run.

        The run's trial number is allocated by the store when it is saved, so
        runs finishing at the same time in different processes never share one.
        """
        started = time.perf_counter()
        created = self.clock()
        config = prepared.config

        def say(message: str, progress: float | None = None) -> None:
            if ctx is not None:
                ctx.report(message, progress=progress)

        def simulated(fraction: float, day: str) -> None:
            if ctx is not None:
                ctx.progress(0.05 + 0.75 * fraction, f"Simulated through {day}")

        last = prepared.sessions[-1]
        say(
            f"Loading {len(prepared.symbols)} symbol(s) from {prepared.warmup_start} to {last}",
            0.02,
        )
        panel = self._panel(prepared.symbols, prepared.calendar, prepared.warmup_start, last)
        warnings = list(prepared.warnings)
        warnings += [f"{n.symbol}: {n.message}" for n in panel.notes]
        start_index = panel.session_index(prepared.sessions[0])
        self._coverage_warnings(panel, start_index, warnings)

        capital = to_cents(config.initial_capital)
        result = ReferenceEngine().run(
            EngineRequest(
                panel=panel,
                strategy=prepared.strategy,
                params=prepared.params,
                execution=config.execution,
                price_basis=config.price_basis,
                initial_capital_cents=capital,
                start_index=start_index,
                on_progress=simulated,
                should_stop=(lambda: ctx.cancel_requested) if ctx is not None else None,
            )
        )
        warnings += result.warnings

        benchmark: BenchmarkResult | None = None
        benchmark_curve: list[float | None] = [None] * len(result.equity)
        if config.benchmark:
            say(f"Running the benchmark: buy and hold {config.benchmark}", 0.82)
            bench = self._benchmark(config, prepared, warnings)
            if bench is not None:
                bench_result, bench_metrics = bench
                by_day = {p.session: p.equity_cents / 100 for p in bench_result.equity}
                benchmark_curve = [by_day.get(p.session) for p in result.equity]
                benchmark = BenchmarkResult(
                    symbol=config.benchmark,
                    final_equity=bench_result.final_equity_cents / 100,
                    metrics=bench_metrics,
                )

        say("Computing metrics", 0.9)
        metrics = self._metrics(result, config, benchmark_curve)
        snapshot_symbols = list(prepared.symbols)
        if benchmark is not None:
            snapshot_symbols.append(benchmark.symbol)
        snapshot = self.data.store.snapshot_hash(snapshot_symbols, prepared.warmup_start, last)
        balances = result.ledger.balances()
        record = RunRecord(
            run_id=_new_run_id(created),
            status=RunStatus.COMPLETED,
            created_at=created,
            duration_s=round(time.perf_counter() - started, 3),
            app_version=__version__,
            config=config,
            config_hash=config.config_hash(),
            data_snapshot_hash=snapshot,
            universe=prepared.universe,
            symbols=prepared.symbols,
            excluded=prepared.excluded,
            first_session=prepared.sessions[0],
            last_session=last,
            sessions=len(result.equity),
            warmup_sessions=prepared.warmup_sessions,
            initial_capital=capital / 100,
            final_equity=result.final_equity_cents / 100,
            assumptions=_assumptions(config, trial_count=0),  # set by the store on save
            metrics=metrics,
            benchmark=benchmark,
            costs=CostTotals(
                commissions=balances.get(FEES, 0) / 100,
                slippage=balances.get(SLIPPAGE, 0) / 100,
                borrow=balances.get(BORROW_COST, 0) / 100,
                dividends=-balances.get(DIVIDENDS, 0) / 100,
                interest=-balances.get(INTEREST, 0) / 100,
            ),
            ledger_entries=len(result.ledger),
            warnings=warnings,
        )
        say("Saving results", 0.97)
        return self.store.save(record, result_frames(result, benchmark_curve))

    def _coverage_warnings(self, panel: MarketPanel, start_index: int, warnings: list[str]) -> None:
        closes = panel.raw["close"]
        for j, symbol in enumerate(panel.symbols):
            column = closes[start_index:, j]
            seen = np.flatnonzero(np.isfinite(column))
            if len(seen) == 0:
                warnings.append(f"{symbol}: no price inside the run period")
                continue
            if seen[0] > 0:
                warnings.append(
                    f"{symbol}: first price on {panel.sessions[start_index + int(seen[0])]}, "
                    "after the run start"
                )
            if seen[-1] < len(column) - 1:
                warnings.append(
                    f"{symbol}: last price on {panel.sessions[start_index + int(seen[-1])]}, "
                    "before the run end"
                )

    def _benchmark(
        self, config: RunConfig, prepared: PreparedRun, warnings: list[str]
    ) -> tuple[RunResult, Metrics] | None:
        symbol = config.benchmark
        if symbol is None:
            return None
        if self.data.store.primary_provider(symbol) is None:
            warnings.append(f"Benchmark {symbol} has no stored data: no benchmark comparison")
            return None
        if calendar_for_symbol(symbol) != prepared.calendar:
            warnings.append(f"Benchmark {symbol} trades on another calendar: skipped")
            return None
        strategy = get_strategy("buy_and_hold")
        panel = self._panel(
            [symbol], prepared.calendar, prepared.sessions[0], prepared.sessions[-1]
        )
        result = ReferenceEngine().run(
            EngineRequest(
                panel=panel,
                strategy=strategy,
                params=parse_params(strategy, {}),
                execution=config.execution.model_copy(update={"allow_short": False}),
                price_basis=config.price_basis,
                initial_capital_cents=to_cents(config.initial_capital),
            )
        )
        return result, self._metrics(result, config, None)

    def _metrics(
        self, result: RunResult, config: RunConfig, benchmark_curve: list[float | None] | None
    ) -> Metrics:
        bench = None
        if benchmark_curve is not None and any(v is not None for v in benchmark_curve):
            bench = np.array([np.nan if v is None else v for v in benchmark_curve])
        return compute_metrics(
            MetricsInput(
                dates=result.sessions,
                equity=np.array([p.equity_cents / 100 for p in result.equity]),
                initial_capital=config.initial_capital,
                fills=result.fills,
                gross_exposure=np.array([p.gross_exposure for p in result.equity]),
                net_exposure=np.array([p.net_exposure for p in result.equity]),
                risk_free_daily=config.execution.daily_cash_rate(),
                benchmark_equity=bench,
                splits=[
                    SplitAdjustment(a.session, a.symbol, a.value, a.cash_cents / 100)
                    for a in result.actions
                    if a.kind == ActionType.SPLIT.value
                ],
                dividends=[
                    DividendCash(a.session, a.symbol, a.cash_cents / 100)
                    for a in result.actions
                    if a.kind == ActionType.DIVIDEND.value
                ],
            )
        )

    def snapshot_changed(self, record: RunRecord) -> bool:
        """True when the stored data a run read has changed since it ran.

        Recomputes the snapshot hash over the same symbols and window. A changed
        hash means re-running the same config would not reproduce the result:
        the data were revised or re-ingested underneath it.
        """
        symbols = list(record.symbols)
        if record.benchmark is not None:
            symbols.append(record.benchmark.symbol)
        calendar = calendar_for_symbol(record.symbols[0])
        start = record.first_session
        if record.warmup_sessions > 0:
            try:
                start = previous_session(calendar, record.first_session, record.warmup_sessions)
            except ValueError:
                start = sessions_in_range(calendar, dt.date(1990, 1, 2), record.first_session)[0]
        current = self.data.store.snapshot_hash(symbols, start, record.last_session)
        return current != record.data_snapshot_hash

    # ------------------------------------------------------------- job

    def run_job(self, config: RunConfig, ctx: ProgressSink) -> dict[str, Any]:
        """The ``backtest`` job: prepare again (the data may have changed since submit), run."""
        prepared = self.prepare(config)
        ctx.report(
            f"Backtest {prepared.config.strategy} on {len(prepared.symbols)} symbol(s), "
            f"{prepared.sessions[0]} to {prepared.sessions[-1]}",
            progress=0.0,
        )
        for item in prepared.excluded:
            ctx.report(f"{item.symbol} excluded: {item.reason}", level=EventLevel.WARN)
        try:
            record = self.execute(prepared, ctx=ctx)
        except RunStoppedError as exc:
            raise JobCancelledError from exc
        m = record.metrics
        summary = (
            f"Run {record.run_id}: final equity {record.final_equity:,.2f}"
            + (f", CAGR {m.cagr:.2%}" if m.cagr is not None else "")
            + (f", Sharpe {m.sharpe:.2f}" if m.sharpe is not None else "")
            + f" (trial {record.assumptions.trial_count}"
            + f" of {record.assumptions.research_family})"
        )
        ctx.report(summary, progress=1.0)
        return {"run_id": record.run_id, "summary": summary}
