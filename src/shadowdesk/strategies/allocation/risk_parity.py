"""Risk parity (inverse volatility): every asset class carries similar risk."""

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

RATIONALE = """\
A classic 60/40 portfolio looks balanced in dollars but not in risk: stocks are
three to four times as volatile as bonds, so they drive almost all of its ups
and downs. Risk parity balances risk instead. Each asset gets a weight
inversely proportional to its recent volatility, so a calm bond fund gets a
large weight and a volatile commodity fund a small one, and each contributes
roughly the same amount of day-to-day risk.

Asness, Frazzini and Pedersen argue that this works because many investors
cannot or will not use leverage: to reach higher returns they overweight risky
assets, which bids those up and leaves safe assets offering more return per
unit of risk. Holding more of the safe assets harvests that premium.

This version is the simple baseline a portfolio manager would start from:
inverse 63-session volatility, ignoring correlations, fully invested without
leverage, rebalanced monthly. It is not a forecast of returns, only a rule for
spreading risk, which makes it a useful reference point for the other
strategies. Without leverage its returns are modest; with a volatility-target
overlay it can be scaled up.
"""


class RiskParityParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    vol_window: int = Field(
        default=63, ge=2, le=504, description="Sessions used to estimate each asset's volatility"
    )


@register_strategy
class RiskParity:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="risk_parity",
        name="Risk Parity (Inverse Volatility)",
        family="allocation",
        summary="Weights inversely proportional to 63-session volatility, fully invested; monthly.",
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Asness, C., Frazzini, A. & Pedersen, L. H.",
                year=2012,
                title="Leverage Aversion and Risk Parity",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="risk_parity_us",
        rules_md=(
            "On the first session of each month, for every asset with `vol_window` daily "
            "returns of history: volatility = sample standard deviation of those returns. "
            "Weight = (1 / volatility) / sum over assets of (1 / volatility). Weights sum "
            "to 100 %. Correlations are ignored."
        ),
        failure_modes=[
            "Rising rates hurt the large bond weight (2022).",
            "Correlations jump towards one in crises, so the risk is less spread than it looks.",
            "Unlevered, its return is low: most of the capital sits in bonds.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = RiskParityParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return params_as(params, RiskParityParams).vol_window + 1

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, RiskParityParams)
        if not monthly_due(view, state):
            return TargetPortfolio.keep(view.as_of)
        need = p.vol_window + 1
        closes = view.matrix("close", need)
        reasons: dict[str, str] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        inverse: dict[str, float] = {}
        for j, symbol in enumerate(view.symbols):
            col = closes[:, j]
            if len(col) < need or not np.isfinite(col).all():
                have = int(np.isfinite(col).sum())
                reasons[symbol] = f"insufficient history: {have}/{need} sessions, flat"
                continue
            vol = float(np.std(col[1:] / col[:-1] - 1.0, ddof=1)) * math.sqrt(252)
            diagnostics[symbol] = {"vol": vol, "close": float(col[-1])}
            if vol <= 0.0:
                reasons[symbol] = "zero volatility: flat"
                continue
            inverse[symbol] = 1.0 / vol
        total = sum(inverse.values())
        weights = {s: v / total for s, v in inverse.items()}
        for symbol, weight in weights.items():
            vol = diagnostics[symbol]["vol"]
            reasons[symbol] = (
                f"volatility {vol:.1%}: weight {weight:.1%} (1/vol, {len(weights)} assets)"
            )
        if weights:
            mark_rebalanced(view, state)
        return TargetPortfolio(view.as_of, weights, reasons, diagnostics)
