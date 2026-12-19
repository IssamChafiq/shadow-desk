"""Engine contract: one strategy, many engines, identical semantics.

An engine takes an :class:`EngineRequest` (data panel, strategy, parameters,
execution model) and returns a :class:`RunResult`. Metrics are never computed
by engines: ``analytics`` derives them from the fills and the equity curve, so
every engine is judged by the same yardstick.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel

from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.ledger import Ledger
from shadowdesk.core.types import Fill, OrderIntent
from shadowdesk.data.schema import PriceBasis
from shadowdesk.strategies.sdk import Strategy

ProgressFn = Callable[[float, str], None]


@dataclass(frozen=True, slots=True)
class EngineRequest:
    panel: MarketPanel
    strategy: Strategy
    params: BaseModel
    execution: ExecutionConfig
    price_basis: PriceBasis
    initial_capital_cents: int
    start_index: int = 0
    """First session of the run; earlier sessions are warm-up history only."""
    end_index: int | None = None
    """Last session of the run (default: the panel's last session)."""
    on_progress: ProgressFn | None = None
    should_stop: Callable[[], bool] | None = None


class RunStoppedError(Exception):
    """The run was cancelled between two sessions."""


@dataclass(frozen=True, slots=True)
class EquityPoint:
    session: dt.date
    equity_cents: int
    cash_cents: int
    gross_exposure: float
    net_exposure: float


@dataclass(frozen=True, slots=True)
class TargetRecord:
    as_of: dt.date
    symbol: str
    weight: float
    reason: str
    diagnostics: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class StackPoint:
    """How a composite target was built on one session (``TargetPortfolio.trace``)."""

    session: dt.date
    values: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class OrderRecord:
    """What became of an order intent: filled, skipped, or still pending at the end."""

    intent: OrderIntent
    status: str
    filled_quantity: float
    session: dt.date | None
    note: str = ""


@dataclass(frozen=True, slots=True)
class PositionRecord:
    session: dt.date
    symbol: str
    quantity: float
    price: float
    value_cents: int
    weight: float


@dataclass(frozen=True, slots=True)
class ActionRecord:
    """A corporate action applied to a held position (raw basis)."""

    session: dt.date
    symbol: str
    kind: str
    value: float
    detail: str
    cash_cents: int


@dataclass(slots=True)
class RunResult:
    engine: str
    sessions: list[dt.date]
    equity: list[EquityPoint]
    fills: list[Fill]
    orders: list[OrderRecord]
    targets: list[TargetRecord]
    positions: list[PositionRecord]
    actions: list[ActionRecord]
    ledger: Ledger
    warnings: list[str] = field(default_factory=list)
    stack: list[StackPoint] = field(default_factory=list)
    """Per-session trace of a composite (sleeve exposures, overlay scales); empty otherwise."""

    @property
    def final_equity_cents(self) -> int:
        return self.equity[-1].equity_cents if self.equity else 0


class EngineAdapter(Protocol):
    name: str

    def run(self, request: EngineRequest) -> RunResult: ...
