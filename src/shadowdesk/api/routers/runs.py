from __future__ import annotations

import datetime as dt
from typing import Annotated, Any

import numpy as np
import polars as pl
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from shadowdesk.analytics.drawdowns import drawdown_series
from shadowdesk.analytics.metrics import METRIC_DEFINITIONS
from shadowdesk.analytics.periodic import ROLLING_WINDOW
from shadowdesk.api.deps import (
    JobQueueDep,
    RunServiceDep,
    ServicesDep,
    domain_errors,
)
from shadowdesk.api.schemas.data import JobAccepted
from shadowdesk.api.schemas.runs import (
    CandleOut,
    CompareRequest,
    CompareResult,
    CompareRun,
    DrawdownSeries,
    EngineOption,
    EngineParity,
    EquitySeries,
    IndicatorSeries,
    JournalEntryOut,
    LedgerPage,
    MetricRow,
    PeriodReturnOut,
    PositionOut,
    PositionsOn,
    PostingOut,
    RunAnalytics,
    RunDefaults,
    RunDetail,
    RunPage,
    RunRequest,
    RunSummary,
    StackSeries,
    SymbolChart,
    TradeMarker,
    TradeOut,
)
from shadowdesk.core.config import RunConfig
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.symbols import InvalidSymbolError, normalize_symbol
from shadowdesk.engines.registry import (
    EngineInfo,
    engine_limits,
    is_installed,
    list_engines,
)
from shadowdesk.jobs.handlers import BACKTEST, LANES
from shadowdesk.runs.models import RunRecord
from shadowdesk.runs.store import RunNotFoundError, RunSort
from shadowdesk.runs.views import (
    METRIC_DIRECTIONS,
    NoOverlapError,
    analytics_view,
    compare_view,
    indicator_series,
    run_label,
)
from shadowdesk.strategies.sdk import list_strategies

router = APIRouter(prefix="/runs", tags=["runs"])


def _invalid(errors: list[dict[str, Any]]) -> RequestValidationError:
    return RequestValidationError(errors)


def _prefixed(exc: ValidationError, *prefix: str) -> RequestValidationError:
    return _invalid(
        [
            {"loc": ("body", *prefix, *err["loc"]), "msg": err["msg"], "type": err["type"]}
            for err in exc.errors(include_url=False)
        ]
    )


def build_config(request: RunRequest, service: RunServiceDep) -> RunConfig:
    """Merge the request with the configured cost defaults into a frozen :class:`RunConfig`."""
    overrides = request.execution.model_dump(exclude_none=True) if request.execution else {}
    try:
        execution = ExecutionConfig.model_validate(
            {**service.default_execution().model_dump(), **overrides}
        )
    except ValidationError as exc:
        raise _prefixed(exc, "execution") from exc
    try:
        return RunConfig.model_validate(
            {**request.model_dump(exclude={"execution"}), "execution": execution}
        )
    except ValidationError as exc:
        raise _prefixed(exc) from exc


@router.post("", operation_id="createRun", status_code=status.HTTP_202_ACCEPTED)
def create_run(
    request: RunRequest, service: RunServiceDep, jobs: JobQueueDep, services: ServicesDep
) -> JobAccepted:
    """Validate a backtest request and queue it; the job result holds the ``run_id``."""
    config = build_config(request, service)
    with domain_errors():
        prepared = service.prepare(config)
        services.vault.check(config.start, config.end)
    resolved = prepared.config  # universe version pinned, parameters resolved
    target = (
        f"{resolved.universe} v{resolved.universe_version}"
        if resolved.universe
        else f"{len(prepared.symbols)} symbol(s)"
    )
    what = resolved.strategy
    if resolved.sleeves:
        what = "stack of " + " + ".join(s.strategy for s in resolved.sleeves)
    if resolved.overlays:
        what += " with " + ", ".join(o.id for o in resolved.overlays)
    job = jobs.submit(
        BACKTEST,
        f"Backtest {what} on {target}"[:200],
        {"config": resolved.model_dump(mode="json")},
        LANES[BACKTEST],
    )
    return JobAccepted(job_id=job.id, state=job.state)


@router.get("", operation_id="listRuns")
def list_runs(
    service: RunServiceDep,
    services: ServicesDep,
    strategy: str | None = None,
    family: Annotated[str | None, Query(description="Research family (strategy:universe).")] = None,
    uses: Annotated[
        str | None, Query(description="Runs of this strategy, alone or as a stack sleeve.")
    ] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    sort: Annotated[
        RunSort, Query(description="created_at: newest first; sharpe: best first.")
    ] = RunSort.CREATED_AT,
) -> RunPage:
    """Stored runs, most recent first unless ``sort`` says otherwise."""
    store = service.store
    records = store.list(
        strategy=strategy,
        family=family,
        uses=uses,
        limit=limit,
        offset=offset,
        sort=sort,
    )
    trials = services.contexts.for_runs(records)
    return RunPage(
        total=store.count(strategy=strategy, family=family, uses=uses),
        items=[RunSummary.of(r, trials[r.run_id]) for r in records],
    )


def _engine_option(info: EngineInfo, strategies: list[str]) -> EngineOption:
    available = is_installed(info.name)
    return EngineOption(
        name=info.name,
        label=info.label,
        available=available,
        note=None if available else "Not installed: run just setup",
        limits=engine_limits(info.name),
        parity={s: EngineParity.measured(info.name, s) for s in strategies},
    )


@router.get("/defaults", operation_id="getRunDefaults")
def get_run_defaults(service: RunServiceDep) -> RunDefaults:
    """Execution schema and configured defaults, capital, benchmark and engines (Lab form)."""
    strategies = [*(meta.id for meta in list_strategies()), "stack"]
    return RunDefaults(
        execution_schema=ExecutionConfig.model_json_schema(),
        execution=service.default_execution().model_dump(mode="json"),
        initial_capital=RunRequest.model_fields["initial_capital"].default,
        benchmark=RunRequest.model_fields["benchmark"].default,
        engines=[_engine_option(e, strategies) for e in list_engines()],
    )


@router.post("/compare", operation_id="compareRuns")
def compare_runs(
    request: CompareRequest, service: RunServiceDep, services: ServicesDep
) -> CompareResult:
    """2-6 runs aligned on their common sessions: curves, metrics, correlations, differences."""
    if len(set(request.run_ids)) != len(request.run_ids):
        raise _invalid(
            [{"loc": ("body", "run_ids"), "msg": "run ids must be unique", "type": "value_error"}]
        )
    records = [_load(service, run_id) for run_id in request.run_ids]
    equities = [service.store.table(r.run_id, "equity") for r in records]
    try:
        view = compare_view(records, equities)
    except NoOverlapError as exc:
        raise _invalid(
            [{"loc": ("body", "run_ids"), "msg": str(exc), "type": "value_error"}]
        ) from exc
    trials = services.contexts.for_runs(records)
    return CompareResult(
        runs=[
            CompareRun(
                run_id=r.run_id,
                label=run_label(r),
                strategy=r.config.strategy,
                first_session=r.first_session,
                last_session=r.last_session,
                assumptions=r.assumptions.model_dump(mode="json"),
                trials=trials[r.run_id],
            )
            for r in records
        ],
        sessions=view.sessions,
        equity=view.equity,
        drawdown=view.drawdown,
        metrics=[
            MetricRow(
                key=key,
                direction=direction,
                values=[_metric(r, key) for r in records],
            )
            for key, direction in METRIC_DIRECTIONS.items()
        ],
        correlation=view.correlation,
        differences=view.differences,
    )


def _metric(record: RunRecord, key: str) -> float | None:
    value = getattr(record.metrics, key)
    return None if value is None else float(value)


def _load(service: RunServiceDep, run_id: str) -> RunRecord:
    try:
        return service.store.load(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown run {run_id}") from exc


def _table(service: RunServiceDep, run_id: str, name: str) -> pl.DataFrame:
    _load(service, run_id)
    return service.store.table(run_id, name)


@router.get("/{run_id}", operation_id="getRun")
def get_run(run_id: str, service: RunServiceDep, services: ServicesDep) -> RunDetail:
    """Config, assumptions, metrics, benchmark, costs and warnings of one run."""
    record = _load(service, run_id)
    return RunDetail.model_validate(
        {
            **record.model_dump(),
            "metric_definitions": METRIC_DEFINITIONS,
            "data_changed": service.snapshot_changed(record),
            "trials": services.contexts.for_runs([record])[record.run_id],
        }
    )


@router.get("/{run_id}/equity", operation_id="getRunEquity")
def get_run_equity(run_id: str, service: RunServiceDep) -> EquitySeries:
    """Equity, cash, exposure and benchmark equity at every session's close."""
    t = _table(service, run_id, "equity")
    return EquitySeries(
        sessions=t["session"].to_list(),
        equity=t["equity"].to_list(),
        cash=t["cash"].to_list(),
        gross_exposure=t["gross_exposure"].to_list(),
        net_exposure=t["net_exposure"].to_list(),
        benchmark_equity=t["benchmark_equity"].to_list(),
    )


@router.get("/{run_id}/stack", operation_id="getRunStack")
def get_run_stack(run_id: str, service: RunServiceDep) -> StackSeries:
    """The composite run's trace: sleeve exposures, ensemble scalars, vol scale, regimes."""
    t = _table(service, run_id, "stack")
    if t.height == 0:
        return StackSeries(sessions=[], series={})
    wide = t.pivot(on="key", index="session", values="value").sort("session")
    keys = sorted(c for c in wide.columns if c != "session")
    return StackSeries(
        sessions=wide["session"].to_list(),
        series={k: [None if v is None or not np.isfinite(v) else v for v in wide[k]] for k in keys},
    )


@router.get("/{run_id}/drawdown", operation_id="getRunDrawdown")
def get_run_drawdown(run_id: str, service: RunServiceDep) -> DrawdownSeries:
    """Underwater curve of the run and of its benchmark."""
    t = _table(service, run_id, "equity")
    drawdown = drawdown_series(t["equity"].to_numpy())
    bench = t["benchmark_equity"]
    bench_dd: list[float | None] = [None] * t.height
    if bench.null_count() < t.height:
        values = bench.fill_null(strategy="forward").to_numpy()
        known = np.isfinite(values)
        series = np.full(t.height, np.nan)
        series[known] = drawdown_series(values[known])
        bench_dd = [None if np.isnan(v) else float(v) for v in series]
    return DrawdownSeries(
        sessions=t["session"].to_list(),
        drawdown=[float(v) for v in drawdown],
        benchmark_drawdown=bench_dd,
    )


@router.get("/{run_id}/trades", operation_id="getRunTrades")
def get_run_trades(
    run_id: str,
    service: RunServiceDep,
    symbol: str | None = None,
) -> list[TradeOut]:
    """Every fill, oldest first, with the reason of the decision behind it."""
    t = _table(service, run_id, "fills")
    if symbol:
        t = t.filter(pl.col("symbol") == symbol.upper())
    return [TradeOut.model_validate(row) for row in t.to_dicts()]


@router.get("/{run_id}/positions", operation_id="getRunPositions")
def get_run_positions(
    run_id: str,
    service: RunServiceDep,
    on: Annotated[
        dt.date | None, Query(description="Session; defaults to the last one of the run.")
    ] = None,
) -> PositionsOn:
    """Holdings at the close of a session (the latest session on or before ``on``)."""
    sessions: list[dt.date] = _table(service, run_id, "equity")["session"].to_list()
    if not sessions:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="the run has no sessions")
    day = sessions[-1] if on is None else max((s for s in sessions if s <= on), default=None)
    if day is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail=f"{on} is before the run's first session"
        )
    t = service.store.table(run_id, "positions").filter(pl.col("session") == day)
    return PositionsOn(
        session=day,
        sessions=sessions,
        positions=[
            PositionOut.model_validate(row)
            for row in t.sort("value", descending=True).drop("session").to_dicts()
        ],
    )


@router.get("/{run_id}/ledger", operation_id="getRunLedger")
def get_run_ledger(
    run_id: str,
    service: RunServiceDep,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> LedgerPage:
    """Journal entries with their postings, in posting order."""
    t = _table(service, run_id, "ledger")
    ids = t["entry_id"].unique(maintain_order=True)
    page = set(ids.slice(offset, limit).to_list())
    entries: list[JournalEntryOut] = []
    for (entry_id, session, memo), rows in t.filter(pl.col("entry_id").is_in(page)).group_by(
        ["entry_id", "session", "memo"], maintain_order=True
    ):
        entries.append(
            JournalEntryOut(
                entry_id=int(entry_id),
                session=session,
                memo=str(memo),
                postings=[
                    PostingOut.model_validate(r)
                    for r in rows.select("account", "debit", "credit").to_dicts()
                ],
            )
        )
    return LedgerPage(total=ids.len(), entries=entries)


@router.get("/{run_id}/analytics", operation_id="getRunAnalytics")
def get_run_analytics(run_id: str, service: RunServiceDep) -> RunAnalytics:
    """Monthly and yearly returns, rolling one-year Sharpe and volatility, exposure, cost drag."""
    record = _load(service, run_id)
    view = analytics_view(
        record, service.store.table(run_id, "equity"), service.store.table(run_id, "fills")
    )
    return RunAnalytics(
        sessions=view.sessions,
        monthly=[PeriodReturnOut.model_validate(p, from_attributes=True) for p in view.monthly],
        yearly=[PeriodReturnOut.model_validate(p, from_attributes=True) for p in view.yearly],
        rolling_window=ROLLING_WINDOW,
        rolling_sharpe=view.rolling_sharpe,
        rolling_volatility=view.rolling_volatility,
        gross_exposure=view.gross_exposure,
        net_exposure=view.net_exposure,
        cumulative_costs=view.cumulative_costs,
        cost_share_of_initial=view.cost_share_of_initial,
        cost_annual_bps=view.cost_annual_bps,
    )


@router.get("/{run_id}/symbols/{symbol}", operation_id="getRunSymbolChart")
def get_run_symbol_chart(run_id: str, symbol: str, service: RunServiceDep) -> SymbolChart:
    """Candles of one symbol over the run, with its trades and the strategy's signal values.

    Candles use the run's price basis. ``adjusted`` candles are adjusted as of
    the run's last session; fills were priced point in time, so a fill price can
    sit off the candle when a dividend came later.
    """
    record = _load(service, run_id)
    try:
        sym = normalize_symbol(symbol)
    except InvalidSymbolError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if sym not in record.symbols:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{sym} is not in run {run_id}")
    try:
        bars = service.data.store.get_bars(
            sym,
            start=record.first_session,
            end=record.last_session,
            basis=record.assumptions.price_basis,
        ).bars
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"no stored bars for {sym}") from exc
    candles = [
        CandleOut(
            session=row["session_date"],
            open=row["open"],
            high=row["high"],
            low=row["low"],
            close=row["close"],
            volume=row["volume"],
        )
        for row in bars.select("session_date", "open", "high", "low", "close", "volume").to_dicts()
    ]
    sessions = [c.session for c in candles]
    indicators, weights = indicator_series(
        service.store.table(run_id, "targets"), sym, sessions, [c.close for c in candles]
    )
    fills = service.store.table(run_id, "fills").filter(pl.col("symbol") == sym)
    return SymbolChart(
        symbol=sym,
        price_basis=record.assumptions.price_basis,
        candles=candles,
        trades=[
            TradeMarker.model_validate(row)
            for row in fills.select(
                "session", "side", "quantity", "fill_price", "reason"
            ).to_dicts()
        ],
        indicators=[IndicatorSeries(name=i.name, pane=i.pane, values=i.values) for i in indicators],
        weights=weights,
        data_changed=service.snapshot_changed(record),
    )
