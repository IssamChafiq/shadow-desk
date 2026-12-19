"""Time-series momentum: follow each asset's own 12-month trend."""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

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

TRADING_DAYS = 252

RATIONALE = """\
Time-series momentum asks a simple question of each asset on its own: has it
gone up over the past year? If yes, hold it; if not, stay out (or go short when
allowed). Unlike cross-sectional momentum, it does not compare assets with each
other, so it can be out of every market at once, which is what protects it in
long bear markets.

Moskowitz, Ooi and Pedersen found this pattern in 58 futures markets, and Hurst,
Ooi and Pedersen traced it back more than a century. The usual explanations are
behavioural: investors under-react to news at first, then over-react as the
trend becomes obvious, and hedgers pay speculators to take the other side.

Each position is scaled so that it would carry about 40 % annualised volatility
on its own, then divided by the number of assets. This risk scaling stops calm
assets such as short Treasuries from being irrelevant and wild ones such as oil
from dominating. The total usually exceeds what the account can hold, so the
gross-exposure cap or a volatility-target overlay scales the whole book down
proportionally. It rebalances monthly, which keeps trading costs modest.
"""


class TsMomentumParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    lookback: int = Field(
        default=252, ge=2, le=504, description="Trend lookback in sessions (252 = 12 months)"
    )
    vol_window: int = Field(
        default=63, ge=2, le=252, description="Sessions used to estimate each asset's volatility"
    )
    target_vol: float = Field(
        default=0.40,
        gt=0,
        le=1.0,
        description="Annualised volatility each position is scaled to before the 1/N split",
    )
    risk_free_rate: float = Field(
        default=0.0,
        ge=0,
        le=0.2,
        description="Annual rate subtracted from the trailing return (excess return)",
    )
    long_short: bool = Field(
        default=False, description="Short assets in a downtrend (the run must allow shorting)"
    )


@register_strategy
class TsMomentum:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="ts_momentum",
        name="Time-Series Momentum",
        family="trend",
        summary=(
            "Long each asset whose 12-month excess return is positive, sized to 40 % vol "
            "per asset; monthly."
        ),
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Moskowitz, T., Ooi, Y. H. & Pedersen, L. H.",
                year=2012,
                title="Time Series Momentum",
            ),
            Reference(
                authors="Hurst, B., Ooi, Y. H. & Pedersen, L. H.",
                year=2017,
                title="A Century of Evidence on Trend-Following Investing",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="core_etf_us",
        can_short=True,
        rules_md=(
            "On the first session of each month, for every asset with `lookback + 1` "
            "closes and `vol_window` returns of history:\n\n"
            "1. Excess return = close / close `lookback` sessions ago - 1 - "
            "`risk_free_rate` x lookback / 252.\n"
            "2. Volatility = sample standard deviation of the last `vol_window` daily "
            "returns x sqrt(252).\n"
            "3. Weight = sign(excess return) x (`target_vol` / volatility) / N, clipped to "
            "[-1, 1], where N is the number of assets with enough history. Negative "
            "signs are flat unless `long_short` is on.\n\n"
            "Between rebalances the positions are kept. The account's gross cap (or a "
            "vol-target overlay) scales the book when the weights add up to more than it allows."
        ),
        failure_modes=[
            "Sharp trend reversals (2009 rebound, 2020 crash and recovery) hit it before "
            "the 12-month signal turns.",
            "Range-bound years with no persistent trend produce small, repeated losses.",
            "Scaled by recent volatility, it holds large positions in calm assets just "
            "before a volatility spike.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = TsMomentumParams

    def warmup_sessions(self, params: BaseModel) -> int:
        p = params_as(params, TsMomentumParams)
        return max(p.lookback, p.vol_window) + 1

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def requires_short(self, params: BaseModel) -> bool:
        return params_as(params, TsMomentumParams).long_short

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, TsMomentumParams)
        if not monthly_due(view, state):
            return TargetPortfolio.keep(view.as_of)
        need = max(p.lookback, p.vol_window) + 1
        closes = view.matrix("close", need)
        reasons: dict[str, str] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        signals: dict[str, tuple[float, float]] = {}
        for j, symbol in enumerate(view.symbols):
            col = closes[:, j]
            if len(col) < need or not np.isfinite(col).all():
                have = int(np.isfinite(col).sum())
                reasons[symbol] = f"insufficient history: {have}/{need} sessions, flat"
                continue
            excess = float(col[-1] / col[-1 - p.lookback] - 1.0) - p.risk_free_rate * (
                p.lookback / TRADING_DAYS
            )
            returns = col[-p.vol_window :] / col[-p.vol_window - 1 : -1] - 1.0
            vol = float(np.std(returns, ddof=1)) * math.sqrt(TRADING_DAYS)
            signals[symbol] = (excess, vol)
            diagnostics[symbol] = {"excess_return": excess, "vol": vol, "close": float(col[-1])}
        if not signals:
            return TargetPortfolio(view.as_of, {}, reasons, diagnostics)
        n = len(signals)
        weights: dict[str, float] = {}
        for symbol, (excess, vol) in signals.items():
            trend = f"{p.lookback}-session excess return {excess:+.1%}"
            if vol <= 0.0:
                reasons[symbol] = f"{trend}, but zero volatility: flat"
                continue
            if excess <= 0.0 and not p.long_short:
                reasons[symbol] = f"{trend} <= 0: flat (long-only)"
                continue
            sign = 1.0 if excess > 0.0 else -1.0
            weight = max(-1.0, min(1.0, sign * (p.target_vol / vol) / n))
            weights[symbol] = weight
            side = "long" if weight > 0 else "short"
            reasons[symbol] = (
                f"{trend}: {side} {abs(weight):.1%} (vol {vol:.1%} scaled to "
                f"{p.target_vol:.0%}, 1/{n})"
            )
            diagnostics[symbol]["raw_weight"] = weight
        mark_rebalanced(view, state)
        return TargetPortfolio(view.as_of, weights, reasons, diagnostics)
