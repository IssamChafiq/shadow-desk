from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.types import FillTiming
from shadowdesk.data.schema import PriceBasis
from shadowdesk.runs.models import RunRecord
from shadowdesk.strategies.sdk import Family, Reference


class StrategyOut(BaseModel):
    id: str
    name: str
    family: Family
    summary: str
    rationale_md: str
    references: list[Reference]
    data_requirements: list[str]
    default_universe: str
    can_short: bool
    params_schema: dict[str, Any] = Field(
        description="JSON Schema of the parameters (drives forms)."
    )
    default_params: dict[str, Any]


class ExecutionOverrides(BaseModel):
    """Overrides of the configured execution defaults; omitted fields keep them."""

    model_config = ConfigDict(extra="forbid")

    fill_timing: FillTiming | None = None
    rebalance_band: float | None = None
    fractional_shares: bool | None = None
    commission_bps: float | None = None
    commission_min: float | None = None
    half_spread_bps: float | None = None
    impact_k: float | None = None
    allow_short: bool | None = None
    borrow_cost_bps_per_year: float | None = None
    cash_rate_annual: float | None = None
    gross_cap: float | None = None


class RunRequest(BaseModel):
    """A backtest request. Exactly one of ``universe`` and ``symbols``."""

    model_config = ConfigDict(extra="forbid")

    strategy: str
    params: dict[str, Any] = Field(default_factory=dict)
    universe: str | None = None
    universe_version: int | None = None
    symbols: list[str] | None = None
    start: dt.date
    end: dt.date
    initial_capital: float = 100_000.0
    price_basis: PriceBasis = PriceBasis.ADJUSTED
    execution: ExecutionOverrides | None = None
    benchmark: str | None = "SPY"
    seed: int = 0
    acknowledged_quality_errors: list[str] = Field(default_factory=list)


class RunSummary(BaseModel):
    run_id: str
    created_at: dt.datetime
    strategy: str
    universe: str | None
    symbols: int
    first_session: dt.date
    last_session: dt.date
    price_basis: PriceBasis
    fill_timing: FillTiming
    frictionless: bool
    final_equity: float
    total_return: float | None
    cagr: float | None
    sharpe: float | None
    max_drawdown: float | None
    trial_count: int
    research_family: str
    warnings: int

    @classmethod
    def of(cls, record: RunRecord) -> RunSummary:
        m = record.metrics
        return cls(
            run_id=record.run_id,
            created_at=record.created_at,
            strategy=record.config.strategy,
            universe=(
                f"{record.universe.name} v{record.universe.version}" if record.universe else None
            ),
            symbols=len(record.symbols),
            first_session=record.first_session,
            last_session=record.last_session,
            price_basis=record.assumptions.price_basis,
            fill_timing=record.assumptions.fill_timing,
            frictionless=record.assumptions.frictionless,
            final_equity=record.final_equity,
            total_return=m.total_return,
            cagr=m.cagr,
            sharpe=m.sharpe,
            max_drawdown=m.max_drawdown,
            trial_count=record.assumptions.trial_count,
            research_family=record.assumptions.research_family,
            warnings=len(record.warnings),
        )


class RunDetail(RunRecord):
    metric_definitions: dict[str, str] = Field(
        description="Formula and plain-language meaning of each metric (UI tooltips)."
    )


class RunPage(BaseModel):
    """One page of stored runs, most recent first."""

    total: int = Field(description="Runs matching the filters, on all pages.")
    items: list[RunSummary]


class EquitySeries(BaseModel):
    """The run's daily book, column by column (one value per session)."""

    sessions: list[dt.date]
    equity: list[float]
    cash: list[float]
    gross_exposure: list[float] = Field(description="Sum of |position value| / equity.")
    net_exposure: list[float] = Field(description="Sum of position value / equity.")
    benchmark_equity: list[float | None] = Field(
        description="Buy-and-hold benchmark through the same engine and costs (null if none)."
    )


class DrawdownSeries(BaseModel):
    """Distance below the running peak, as a negative fraction (-0.2 = 20 % below)."""

    sessions: list[dt.date]
    drawdown: list[float]
    benchmark_drawdown: list[float | None]


class TradeOut(BaseModel):
    """A fill and the reason of the decision behind it."""

    session: dt.date = Field(description="Session the order filled in.")
    decided_on: dt.date = Field(description="Session whose data produced the decision.")
    symbol: str
    side: str
    quantity: float
    reference_price: float = Field(description="Price before slippage (open or close).")
    fill_price: float = Field(description="Price paid or received, slippage included.")
    commission: float
    slippage_cost: float
    reason: str


class PositionOut(BaseModel):
    symbol: str
    quantity: float
    price: float
    value: float
    weight: float = Field(description="Share of equity, negative when short.")


class PositionsOn(BaseModel):
    """Holdings at the close of one session."""

    session: dt.date
    sessions: list[dt.date] = Field(description="Every session of the run (for a date picker).")
    positions: list[PositionOut]


class PostingOut(BaseModel):
    account: str
    debit: float
    credit: float


class JournalEntryOut(BaseModel):
    entry_id: int
    session: dt.date
    memo: str
    postings: list[PostingOut]


class LedgerPage(BaseModel):
    """Double-entry journal of the run, in posting order."""

    total: int = Field(description="Journal entries in the run.")
    entries: list[JournalEntryOut]
