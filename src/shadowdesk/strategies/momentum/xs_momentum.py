"""Cross-sectional momentum: hold last year's relative winners."""

from __future__ import annotations

import math
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.schedule import mark_rebalanced, monthly_due
from shadowdesk.strategies.sdk import (
    Reference,
    StrategyMeta,
    StrategyState,
    params_as,
    register_strategy,
)

RATIONALE = """\
Cross-sectional momentum ranks assets against each other: the ones that rose
most over the past year tend to keep outperforming the ones that rose least
over the next few months. Jegadeesh and Titman documented it on US stocks in
1993, and Asness, Moskowitz and Pedersen found it in every asset class they
looked at, from equity indices to currencies.

The ranking uses the "12-1" return: from twelve months ago to one month ago.
The most recent month is skipped because very short-term returns tend to
reverse (a bid-ask bounce and liquidity effect), which would otherwise pollute
the signal.

The strategy holds the top 30 % of the universe in equal weight and rebalances
monthly. It is always invested: in a falling market it holds the assets that
fall least, so it does not protect against bear markets the way time-series
momentum can. On sector ETFs it is a sector-rotation strategy; on single stocks
it is the classic momentum factor, with the survivorship bias of a universe
picked from today's large companies.
"""


class XsMomentumParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    lookback: int = Field(
        default=252, ge=3, le=504, description="Ranking window start, sessions ago (252 = 12m)"
    )
    skip: int = Field(
        default=21, ge=0, le=126, description="Most recent sessions left out (21 = 1 month)"
    )
    top_fraction: float = Field(
        default=0.30, gt=0, le=1.0, description="Share of ranked assets held (rounded up)"
    )

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.skip >= self.lookback:
            raise ValueError("skip must be shorter than lookback")
        return self


@register_strategy
class XsMomentum:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="xs_momentum",
        name="Cross-Sectional Momentum",
        family="momentum",
        summary="Hold the top 30 % of assets by 12-1 month return, equal weight; monthly.",
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Jegadeesh, N. & Titman, S.",
                year=1993,
                title="Returns to Buying Winners and Selling Losers",
            ),
            Reference(
                authors="Asness, C., Moskowitz, T. & Pedersen, L. H.",
                year=2013,
                title="Value and Momentum Everywhere",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="sectors_us",
        rules_md=(
            "On the first session of each month:\n\n"
            "1. For every asset with closes `lookback` and `skip` sessions ago, compute the "
            "12-1 return = close[t - skip] / close[t - lookback] - 1.\n"
            "2. Rank them (ties by symbol). Hold the top ceil(`top_fraction` x N) at "
            "equal weight; the rest are flat.\n\n"
            "Assets listed later join the ranking once they have `lookback` sessions."
        ),
        failure_modes=[
            "Momentum crashes: sharp market rebounds (2009) reward last year's losers.",
            "Always invested: it falls with the market in broad bear markets.",
            "With few assets (11 sectors) a single ranking change moves a third of the book.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = XsMomentumParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return params_as(params, XsMomentumParams).lookback + 1

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, XsMomentumParams)
        if not monthly_due(view, state):
            return TargetPortfolio.keep(view.as_of)
        closes = view.matrix("close", p.lookback + 1)
        reasons: dict[str, str] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        scores: list[tuple[float, str]] = []
        for j, symbol in enumerate(view.symbols):
            col = closes[:, j]
            if len(col) < p.lookback + 1:
                reasons[symbol] = f"insufficient history: {len(col)}/{p.lookback + 1}, flat"
                continue
            start, end = float(col[0]), float(col[-1 - p.skip])
            if not (math.isfinite(start) and math.isfinite(end) and start > 0):
                reasons[symbol] = "no price at the start of the ranking window: flat"
                continue
            score = end / start - 1.0
            scores.append((score, symbol))
            diagnostics[symbol] = {"momentum_12_1": score, "close": float(col[-1])}
        if not scores:
            return TargetPortfolio(view.as_of, {}, reasons, diagnostics)
        ranked = sorted(scores, key=lambda s: (-s[0], s[1]))
        hold = max(1, math.ceil(p.top_fraction * len(ranked) - 1e-9))
        weight = 1.0 / hold
        weights: dict[str, float] = {}
        for rank, (score, symbol) in enumerate(ranked, start=1):
            diagnostics[symbol]["rank"] = float(rank)
            label = f"12-1 return {score:+.1%}, rank {rank}/{len(ranked)}"
            if rank <= hold:
                weights[symbol] = weight
                reasons[symbol] = f"{label} (top {hold}): long {weight:.1%}"
            else:
                reasons[symbol] = f"{label}: below the top {hold}, flat"
        mark_rebalanced(view, state)
        return TargetPortfolio(view.as_of, weights, reasons, diagnostics)
