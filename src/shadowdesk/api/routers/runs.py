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
from shadowdesk.api.deps import JobQueueDep, RunServiceDep
from shadowdesk.api.schemas.data import JobAccepted
from shadowdesk.api.schemas.runs import (
    DrawdownSeries,
    EquitySeries,
    JournalEntryOut,
    LedgerPage,
    PositionOut,
    PositionsOn,
    PostingOut,
    RunDetail,
    RunPage,
    RunRequest,
    RunSummary,
    TradeOut,
)
from shadowdesk.core.config import RunConfig
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.jobs.handlers import BACKTEST, LANES
from shadowdesk.runs.models import RunRecord
from shadowdesk.runs.service import RunSetupError
from shadowdesk.runs.store import RunNotFoundError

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
def create_run(request: RunRequest, service: RunServiceDep, jobs: JobQueueDep) -> JobAccepted:
    """Validate a backtest request and queue it; the job result holds the ``run_id``."""
    config = build_config(request, service)
    try:
        prepared = service.prepare(config)
    except RunSetupError as exc:
        raise _invalid(
            [{"loc": ("body", exc.field), "msg": exc.message, "type": "value_error"}]
        ) from exc
    resolved = prepared.config  # universe version pinned, parameters resolved
    target = (
        f"{resolved.universe} v{resolved.universe_version}"
        if resolved.universe
        else f"{len(prepared.symbols)} symbol(s)"
    )
    job = jobs.submit(
        BACKTEST,
        f"Backtest {resolved.strategy} on {target}",
        {"config": resolved.model_dump(mode="json")},
        LANES[BACKTEST],
    )
    return JobAccepted(job_id=job.id, state=job.state)


@router.get("", operation_id="listRuns")
def list_runs(
    service: RunServiceDep,
    strategy: str | None = None,
    family: Annotated[str | None, Query(description="Research family (strategy:universe).")] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> RunPage:
    """Stored runs, most recent first."""
    store = service.store
    return RunPage(
        total=store.count(strategy=strategy, family=family),
        items=[
            RunSummary.of(r)
            for r in store.list(strategy=strategy, family=family, limit=limit, offset=offset)
        ],
    )


def _load(service: RunServiceDep, run_id: str) -> RunRecord:
    try:
        return service.store.load(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"unknown run {run_id}") from exc


def _table(service: RunServiceDep, run_id: str, name: str) -> pl.DataFrame:
    _load(service, run_id)
    return service.store.table(run_id, name)


@router.get("/{run_id}", operation_id="getRun")
def get_run(run_id: str, service: RunServiceDep) -> RunDetail:
    """Config, assumptions, metrics, benchmark, costs and warnings of one run."""
    record = _load(service, run_id)
    return RunDetail.model_validate(
        {**record.model_dump(), "metric_definitions": METRIC_DEFINITIONS}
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
