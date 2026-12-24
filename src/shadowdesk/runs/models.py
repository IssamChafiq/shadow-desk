"""What a stored run says about itself.

Every result carries its assumptions: engine, price basis, costs, fill timing
and the number of trials behind it. A number without them is not shown.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.core.config import RunConfig
from shadowdesk.core.types import FillTiming
from shadowdesk.data.schema import PriceBasis


class RunStatus(StrEnum):
    COMPLETED = "completed"


class ExcludedSymbol(BaseModel):
    symbol: str
    reason: str


class UniverseUsed(BaseModel):
    name: str
    version: int


class RunAssumptions(BaseModel):
    """The labels every result is shown with."""

    engine: str
    price_basis: PriceBasis
    fill_timing: FillTiming
    fill_timing_label: str
    commission: str
    slippage: str
    frictionless: bool
    rebalance_band: float
    fractional_shares: bool
    shorting: str
    gross_cap: float
    margin: str = "none (no leverage)"
    risk_free: str
    trial_count: int = Field(
        description="Trials in this research family when the run was made, this one included."
    )
    research_family: str


class CostTotals(BaseModel):
    """Money paid and received over the run, in the account currency."""

    commissions: float
    slippage: float
    borrow: float
    dividends: float
    interest: float
    margin_interest: float = 0.0
    """Interest paid on borrowed cash when leveraged (0 for older runs)."""


class BenchmarkResult(BaseModel):
    symbol: str
    strategy: str = "buy_and_hold"
    final_equity: float
    metrics: Metrics


class RunRecord(BaseModel):
    run_id: str
    status: RunStatus
    created_at: dt.datetime
    duration_s: float
    app_version: str
    config: RunConfig
    config_hash: str
    data_snapshot_hash: str
    universe: UniverseUsed | None
    symbols: list[str]
    excluded: list[ExcludedSymbol]
    first_session: dt.date
    last_session: dt.date
    sessions: int
    warmup_sessions: int
    initial_capital: float
    final_equity: float
    assumptions: RunAssumptions
    metrics: Metrics
    benchmark: BenchmarkResult | None
    costs: CostTotals
    ledger_entries: int
    warnings: list[str]
