from __future__ import annotations

import datetime as dt
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, status

from shadowdesk.api.deps import DataServiceDep, JobQueueDep
from shadowdesk.api.schemas.data import (
    ActionOut,
    AdjustmentNoteOut,
    BarOut,
    BarsResponse,
    CoverageResponse,
    JobAccepted,
    QualityCounts,
    QualityOverview,
    RefreshRequest,
    SymbolCoverageOut,
    UniverseRef,
)
from shadowdesk.data.quality import CheckStatus, QualityReport
from shadowdesk.data.schema import PriceBasis
from shadowdesk.data.symbols import InvalidSymbolError, normalize_symbol
from shadowdesk.jobs.handlers import DATA_REFRESH, LANES

router = APIRouter(prefix="/data", tags=["data"])


def _symbol(raw: str) -> str:
    try:
        return normalize_symbol(raw)
    except InvalidSymbolError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc


@router.get("/symbols", operation_id="listDataSymbols")
def list_symbols(
    service: DataServiceDep, universe: str | None = None, version: int | None = None
) -> CoverageResponse:
    """Coverage per symbol: a universe's symbols (ingested or not), or everything stored."""
    ref: UniverseRef | None = None
    symbols: list[str] | None = None
    if universe is not None:
        try:
            u = service.universes.get(universe, version)
        except KeyError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc.args[0])) from exc
        ref = UniverseRef(name=u.name, version=u.version)
        symbols = u.symbols
    items = [SymbolCoverageOut(**asdict(c)) for c in service.coverage(symbols)]
    return CoverageResponse(
        universe=ref, latest_session=service.store.latest_session(), items=items
    )


@router.get("/symbols/{symbol}/bars", operation_id="getSymbolBars")
def get_bars(
    service: DataServiceDep,
    symbol: str,
    start: dt.date | None = None,
    end: dt.date | None = None,
    basis: PriceBasis = PriceBasis.ADJUSTED,
) -> BarsResponse:
    """Daily bars on a price basis. ``adjusted`` is computed on read."""
    sym = _symbol(symbol)
    if start is not None and end is not None and start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="start is after end")
    try:
        result = service.store.get_bars(sym, start=start, end=end, basis=basis)
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"no stored bars for {sym}") from exc
    return BarsResponse(
        symbol=result.symbol,
        provider=result.provider,
        basis=result.basis,
        bars=[BarOut(**row) for row in result.bars.select(*BarOut.model_fields).to_dicts()],
        actions=[ActionOut(**row) for row in result.actions.to_dicts()],
        notes=[
            AdjustmentNoteOut(ex_date=n.ex_date, type=n.type, value=n.value, reason=n.reason)
            for n in result.notes
        ],
    )


@router.post("/refresh", operation_id="refreshData", status_code=status.HTTP_202_ACCEPTED)
def refresh(service: DataServiceDep, jobs: JobQueueDep, request: RefreshRequest) -> JobAccepted:
    """Queue an ingest job; follow it with ``GET /jobs/{id}/events`` (SSE) or ``GET /jobs/{id}``."""
    if request.universe is not None:
        try:
            universe = service.universes.get(request.universe, request.version)
        except KeyError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc.args[0])) from exc
        symbols = universe.symbols
        target = f"{universe.name} v{universe.version}"
    else:
        symbols = request.symbols or []
        target = ", ".join(symbols) if len(symbols) <= 3 else f"{len(symbols)} symbols"
    mode = "full re-ingest" if request.full else "refresh"
    job = jobs.submit(
        DATA_REFRESH,
        f"Data {mode}: {target}",
        {"symbols": list(symbols), "full": request.full},
        LANES[DATA_REFRESH],
    )
    return JobAccepted(job_id=job.id, state=job.state)


@router.get("/quality", operation_id="getDataQuality")
def get_quality(service: DataServiceDep) -> QualityOverview:
    """Latest quality report of every ingested symbol."""
    reports = service.quality_reports()
    counts = QualityCounts(
        ok=sum(r.status is CheckStatus.OK for r in reports),
        warn=sum(r.status is CheckStatus.WARN for r in reports),
        error=sum(r.status is CheckStatus.ERROR for r in reports),
    )
    return QualityOverview(counts=counts, reports=reports)


@router.get("/quality/{symbol}", operation_id="getSymbolQuality")
def get_symbol_quality(service: DataServiceDep, symbol: str) -> QualityReport:
    report = service.quality.load(_symbol(symbol))
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"no quality report for {symbol}")
    return report
