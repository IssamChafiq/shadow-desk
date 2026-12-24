from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.config import EngineName, OverlaySpec, SleeveSpec
from shadowdesk.core.types import FillTiming
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.parity import ParityStatus, parity_for
from shadowdesk.jobs.models import JobState
from shadowdesk.runs.models import RunRecord
from shadowdesk.strategies.sdk import Family, Reference
from shadowdesk.validation.models import TrialContext


class EngineParity(BaseModel):
    """How closely one engine was measured to trade like the reference on one strategy."""

    engine: str
    status: ParityStatus
    note: str
    trades: int = Field(description="Fills compared (0 for the reference engine).")
    datasets: int = Field(
        description="Test markets the strategy traded on (0 for the reference engine)."
    )

    @classmethod
    def measured(cls, engine: str, strategy: str) -> EngineParity:
        """The status on file; ``strategy`` is a strategy id, or ``stack`` for a composite."""
        result = parity_for(engine, strategy)
        return cls(
            engine=engine,
            status=result.status,
            note=result.note,
            trades=result.trades,
            datasets=result.datasets,
        )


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
    rules_md: str = Field(description="The exact rules in plain language (markdown).")
    failure_modes: list[str] = Field(description="Conditions in which the strategy loses.")
    params_schema: dict[str, Any] = Field(
        description="JSON Schema of the parameters (drives forms)."
    )
    default_params: dict[str, Any]
    parity: list[EngineParity] = Field(
        default_factory=list, description="Cross-engine parity status."
    )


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
    margin_spread_bps_per_year: float | None = None


class RunRequest(BaseModel):
    """A backtest request. Exactly one of ``universe`` and ``symbols``, or ``sleeves``.

    A composite run has ``strategy = "stack"`` and its strategies in ``sleeves``;
    ``overlays`` apply in list order to any run (sleeve, combine, portfolio stages).
    """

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
    overlays: list[OverlaySpec] = Field(default_factory=list)
    sleeves: list[SleeveSpec] | None = None
    engine: EngineName = "reference"


class RunSummary(BaseModel):
    run_id: str
    created_at: dt.datetime
    strategy: str
    engine: str
    sleeves: list[str] = Field(default_factory=list, description="Sleeve strategies of a stack.")
    overlays: list[str] = Field(default_factory=list)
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
    trial_count: int = Field(description="The family's trials when the run was made.")
    trials: TrialContext = Field(description="The family's trials and the run's DSR, as of now.")
    research_family: str
    warnings: int

    @classmethod
    def of(cls, record: RunRecord, trials: TrialContext) -> RunSummary:
        m = record.metrics
        return cls(
            run_id=record.run_id,
            created_at=record.created_at,
            strategy=record.config.strategy,
            engine=record.assumptions.engine,
            sleeves=[s.strategy for s in record.config.sleeves or []],
            overlays=[o.id for o in record.config.overlays],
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
            trials=trials,
            research_family=record.assumptions.research_family,
            warnings=len(record.warnings),
        )


class StackSeries(BaseModel):
    """How a composite run built its book, session by session (empty for single runs).

    Keys: ``sleeve.<label>.gross`` (gross weight each sleeve contributes after the
    ensemble), ``sleeve.<label>.raw_gross`` (before), ``ensemble.<label>.scalar``,
    ``vol_target.scale``, ``vol_target.ex_ante``, ``regime.<label>.on`` (share of the
    sleeve's symbols switched on), ``drawdown_brake.*``, ``stack.gross``, ``stack.net``.
    """

    sessions: list[dt.date]
    series: dict[str, list[float | None]]


class RunDetail(RunRecord):
    metric_definitions: dict[str, str] = Field(
        description="Formula and plain-language meaning of each metric (UI tooltips)."
    )
    data_changed: bool = Field(
        description="The stored data differ from the run's snapshot: a re-run would differ."
    )
    trials: TrialContext = Field(description="The family's trials and the run's DSR, as of now.")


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
        description="Buy-and-hold benchmark on the reference engine, same costs (null if none)."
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


class PeriodReturnOut(BaseModel):
    year: int
    month: int | None = Field(description="1-12, or null for a whole year.")
    value: float = Field(description="Compounded return of the period (0.01 = 1 %).")
    sessions: int


class RunAnalytics(BaseModel):
    """Series for the Run detail overview, one value per session where listed."""

    sessions: list[dt.date]
    monthly: list[PeriodReturnOut]
    yearly: list[PeriodReturnOut]
    rolling_window: int = Field(description="Sessions in the rolling window (252 = one year).")
    rolling_sharpe: list[float | None] = Field(description="Null until a full window exists.")
    rolling_volatility: list[float | None]
    gross_exposure: list[float]
    net_exposure: list[float]
    cumulative_costs: list[float] = Field(
        description="Commissions plus slippage paid up to each session, in currency."
    )
    cost_share_of_initial: list[float]
    cost_annual_bps: float | None = Field(
        description="Frictions per year in basis points of mean equity."
    )


class CandleOut(BaseModel):
    session: dt.date
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: int | None


class TradeMarker(BaseModel):
    session: dt.date
    side: str
    quantity: float
    fill_price: float
    reason: str


class IndicatorSeries(BaseModel):
    name: str
    pane: str = Field(description="'price' when on the price scale, else 'separate'.")
    values: list[float | None] = Field(description="Aligned on the candles' sessions.")


class SymbolChart(BaseModel):
    """One symbol over the run: candles on the run's basis, trades and signal values."""

    symbol: str
    price_basis: PriceBasis
    candles: list[CandleOut]
    trades: list[TradeMarker]
    indicators: list[IndicatorSeries]
    weights: list[float | None] = Field(description="Target weight decided at each session.")
    data_changed: bool = Field(
        description="The stored data differ from the run's snapshot: candles may not match."
    )


class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_ids: list[str] = Field(min_length=2, max_length=6)


class CompareRun(BaseModel):
    run_id: str
    label: str
    strategy: str
    first_session: dt.date
    last_session: dt.date
    assumptions: dict[str, Any]
    trials: TrialContext


class MetricRow(BaseModel):
    key: str
    direction: str = Field(description="'higher', 'lower' or 'neutral': which value is best.")
    values: list[float | None] = Field(description="One per run, in request order.")


class CompareResult(BaseModel):
    """2-6 runs aligned on their common sessions."""

    runs: list[CompareRun]
    sessions: list[dt.date] = Field(description="Sessions common to every run.")
    equity: list[list[float]] = Field(
        description="Per run: equity / equity on the first common session."
    )
    drawdown: list[list[float]] = Field(description="Per run: drawdown of the rebased curve.")
    metrics: list[MetricRow] = Field(description="Full-run metrics of each run.")
    correlation: list[list[float | None]] = Field(
        description="Correlation of daily returns over the common sessions."
    )
    differences: list[str] = Field(description="Assumptions that differ between the runs.")


class EngineOption(BaseModel):
    name: str
    label: str
    available: bool
    note: str | None = None
    limits: list[str] = Field(
        default_factory=list, description="Settings the engine cannot run, in short."
    )
    parity: dict[str, EngineParity] = Field(
        default_factory=dict,
        description="Parity status by strategy id, plus `stack` for composites.",
    )


class RunDefaults(BaseModel):
    """What the Lab needs to build a run form."""

    execution_schema: dict[str, Any] = Field(description="JSON Schema of the execution model.")
    execution: dict[str, Any] = Field(description="Configured execution defaults.")
    initial_capital: float
    benchmark: str | None
    engines: list[EngineOption]


class TrialsOut(BaseModel):
    """Trial registry of one research family.

    A trial is one configuration tried: a run, a sweep point or a walk-forward
    parameter set.
    """

    family: str
    trial_count: int = Field(description="Configurations already tried in this family.")
    next_trial: int = Field(description="Trial number the next run in this family will get.")
    sharpe_std: float | None = Field(
        description="Standard deviation of the trials' Sharpe ratios, annualised "
        "(null below two Sharpes)."
    )
    expected_max_sharpe: float | None = Field(
        description="Best annualised Sharpe expected by luck alone among this many trials."
    )


class StudyAccepted(BaseModel):
    """A queued study: follow the job, then read the study."""

    study_id: str
    job_id: str
    state: JobState


class UnlockRequest(BaseModel):
    """Why the vault is being opened; the reason is logged for good."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=10, max_length=500)


class PresetOut(BaseModel):
    """A ready-made run: the Lab fills its form with it."""

    id: str
    name: str
    summary: str
    description_md: str
    strategy: str
    sleeves: list[SleeveSpec]
    overlays: list[OverlaySpec]


class OverlayOut(BaseModel):
    id: str
    name: str
    stage: Literal["sleeve", "combine", "portfolio"] = Field(
        description="sleeve: each sleeve alone; combine: merges sleeves; portfolio: the whole book."
    )
    summary: str
    rationale_md: str
    rules_md: str
    references: list[Reference]
    path_dependent: bool = Field(
        description="The output depends on the overlay's own past decisions (stops, brake)."
    )
    params_schema: dict[str, Any]
    default_params: dict[str, Any]
