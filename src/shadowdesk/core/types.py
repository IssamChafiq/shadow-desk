"""Domain types shared by strategies, engines and analytics.

These are the nouns of the glossary. A strategy produces a
:class:`TargetPortfolio`; the portfolio logic turns it into
:class:`OrderIntent` records; an engine executes them as :class:`Fill` records.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


class FillTiming(StrEnum):
    """When an order decided after the close of session *t* is executed.

    ``next_open`` is the default and the honest one: the decision uses the close
    of *t*, so the earliest realistic execution is the open of *t + 1*.
    ``same_close`` assumes a market-on-close order filled at the very price the
    decision was computed from. That is optimistic, and labelled as such in the UI.
    """

    NEXT_OPEN = "next_open"
    SAME_CLOSE = "same_close"


class TargetPortfolioError(ValueError):
    """A strategy returned an invalid target (bad weight, missing reason)."""


def _frozen[K, V](mapping: Mapping[K, V]) -> Mapping[K, V]:
    return MappingProxyType(dict(mapping))


@dataclass(frozen=True, slots=True)
class TargetPortfolio:
    """The only output of a strategy: target weights with their reasons.

    ``weights`` are fractions of account equity in ``[-1, 1]``: ``0.25`` means
    "hold a long position worth a quarter of equity", ``-0.1`` a short worth a
    tenth. Symbols that are absent have a target of zero.

    ``reasons`` explain each non-zero weight in plain words (shown as the "why"
    in the UI), and ``diagnostics`` hold the indicator values behind them. The
    reasons are required: this is a learning tool, and an unexplained position
    teaches nothing.

    ``rebalance=False`` means "keep whatever is held, do not trade" (see :meth:`keep`).

    ``trace`` carries numbers about how the target was built (a composite's sleeve
    exposures, an overlay's scale): the engine stores them as a time series.
    """

    as_of: dt.date
    weights: Mapping[str, float] = field(default_factory=dict)
    reasons: Mapping[str, str] = field(default_factory=dict)
    diagnostics: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    rebalance: bool = True
    trace: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for symbol, weight in self.weights.items():
            if not math.isfinite(weight) or not -1.0 <= weight <= 1.0:
                raise TargetPortfolioError(f"{symbol}: weight {weight} is outside [-1, 1]")
            if weight != 0.0 and not self.reasons.get(symbol, "").strip():
                raise TargetPortfolioError(f"{symbol}: non-zero weight {weight} has no reason")
        object.__setattr__(self, "weights", _frozen(self.weights))
        object.__setattr__(self, "reasons", _frozen(self.reasons))
        object.__setattr__(self, "diagnostics", _frozen(self.diagnostics))
        object.__setattr__(self, "trace", MappingProxyType(dict(self.trace)))

    @classmethod
    def keep(
        cls,
        as_of: dt.date,
        reasons: Mapping[str, str] | None = None,
        diagnostics: Mapping[str, Mapping[str, float]] | None = None,
    ) -> TargetPortfolio:
        """Hold the current positions unchanged: no orders are created."""
        return cls(as_of, {}, reasons or {}, diagnostics or {}, rebalance=False)

    @property
    def gross(self) -> float:
        return sum(abs(w) for w in self.weights.values())


@dataclass(frozen=True, slots=True)
class OrderIntent:
    """An order decided after the close of ``decided_on``, before it is sized.

    The final share count is only known at fill time, because it depends on the
    fill price and on equity at that moment. ``est_quantity`` is the size at the
    decision close, kept for the journal.
    """

    decided_on: dt.date
    symbol: str
    side: Side
    target_weight: float
    current_weight: float
    reason: str
    est_quantity: float


@dataclass(frozen=True, slots=True)
class Fill:
    """An executed order.

    ``reference_price`` is the market price the order was filled against (the
    open, or the close for ``same_close``); ``fill_price`` adds slippage against
    us. ``slippage_cost`` is ``|fill - reference| x quantity`` in currency units.
    """

    session: dt.date
    symbol: str
    side: Side
    quantity: float
    reference_price: float
    fill_price: float
    commission: float
    slippage_cost: float
    reason: str
    decided_on: dt.date

    @property
    def notional(self) -> float:
        return self.quantity * self.fill_price

    @property
    def signed_quantity(self) -> float:
        return self.quantity if self.side is Side.BUY else -self.quantity
