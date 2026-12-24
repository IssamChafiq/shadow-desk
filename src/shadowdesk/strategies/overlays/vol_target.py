"""Volatility targeting: scale the whole book so its expected volatility is constant."""

from __future__ import annotations

import math
import warnings
from typing import ClassVar, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.overlays.ensemble import TRADING_DAYS, portfolio_vol
from shadowdesk.strategies.overlays.sdk import (
    OverlayContext,
    OverlayMeta,
    adjust,
    register_overlay,
)
from shadowdesk.strategies.sdk import Reference, StrategyState, params_as

RATIONALE = """\
Volatility clusters: calm weeks follow calm weeks and turbulent weeks follow
turbulent ones, while average returns change much less. Moreira and Muir showed
that taking less risk when recent volatility is high, and more when it is low,
raises risk-adjusted returns for many portfolios. This overlay estimates the
book's ex-ante volatility every session and scales every weight by the same
factor so the expected volatility matches the target, 10 % a year by default.
Above a scale of one the account borrows on margin, which costs interest, up to
the leverage cap. This is not volatility trading with options: here volatility
only sets the position size.
"""


class VolTargetParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target_vol: float = Field(
        default=0.10, gt=0.01, le=0.5, description="Annualised volatility target (0.10 = 10 %)"
    )
    max_leverage: float = Field(
        default=2.0, ge=0.1, le=2.0, description="Cap on gross exposure after scaling"
    )
    estimator: Literal["ewma", "garch"] = Field(
        default="ewma", description="EWMA covariance, or GARCH(1,1) on the book's returns"
    )
    vol_lookback: int = Field(
        default=126, ge=21, le=756, description="Sessions of returns behind the EWMA estimate"
    )
    ewma_lambda: float = Field(default=0.94, gt=0.5, lt=1.0, description="EWMA decay")
    garch_min_obs: int = Field(
        default=504, ge=252, le=5000, description="Returns needed before GARCH is fitted"
    )


def _garch_forecast(returns_pct: np.ndarray, omega: float, alpha: float, beta: float) -> float:
    """Next-session variance from a GARCH(1,1) filtered over ``returns_pct`` (in %^2)."""
    persistence = alpha + beta
    variance = omega / (1.0 - persistence) if persistence < 1.0 else float(np.var(returns_pct))
    for r in returns_pct:
        variance = omega + alpha * r * r + beta * variance
    return variance


@register_overlay
class VolTarget:
    meta: ClassVar[OverlayMeta] = OverlayMeta(
        id="vol_target",
        name="Volatility target",
        stage="portfolio",
        summary="Scale the book so its ex-ante volatility is 10 % a year, leverage up to 2x.",
        rationale_md=RATIONALE,
        rules_md=(
            "After every close: ex-ante volatility s of the current weights w.\n\n"
            "- **ewma:** s = sqrt(w' S w x 252), S the EWMA covariance (`ewma_lambda`) of "
            "the last `vol_lookback` daily returns.\n"
            "- **garch:** the book's past daily returns under today's weights (all history "
            "in the panel); a GARCH(1,1) is refitted on that expanding window on the first "
            "session of each month and filtered over the last 252 sessions. EWMA is used "
            "until `garch_min_obs` returns exist or if the fit fails.\n\n"
            "Scale = min(`target_vol` / s, `max_leverage` / gross). Every weight is "
            "multiplied by the scale and clipped to [-1, 1]. Above 1 the account borrows "
            "cash at the cash rate plus the margin spread."
        ),
        references=[
            Reference(
                authors="Moreira, A. & Muir, T.",
                year=2017,
                title="Volatility-Managed Portfolios",
            ),
            Reference(
                authors="Bollerslev, T.",
                year=1986,
                title="Generalized Autoregressive Conditional Heteroskedasticity",
            ),
        ],
    )
    Params: ClassVar[type[BaseModel]] = VolTargetParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return params_as(params, VolTargetParams).vol_lookback + 1

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState({"garch": None, "fitted": None})

    def _garch_vol(
        self, view: DataView, weights: dict[str, float], p: VolTargetParams, state: StrategyState
    ) -> float:
        from arch import arch_model

        symbols = list(weights)
        closes = view.matrix("close", symbols=symbols)
        with np.errstate(divide="ignore", invalid="ignore"):
            returns = closes[1:] / closes[:-1] - 1.0
        complete = np.isfinite(returns).all(axis=1)
        if not complete.any():
            return math.nan
        first = int(np.argmax(complete))
        book = np.nan_to_num(returns[first:]) @ np.array([weights[s] for s in symbols]) * 100
        if len(book) < p.garch_min_obs:
            return math.nan
        month = (view.as_of.year, view.as_of.month)
        if state.values["fitted"] != month:
            state.values["fitted"] = month
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fit = arch_model(
                    book, mean="zero", vol="garch", p=1, q=1, dist="normal", rescale=False
                ).fit(disp="off", show_warning=False)
            values = fit.params
            ok = fit.convergence_flag == 0
            state.values["garch"] = (
                (float(values["omega"]), float(values["alpha[1]"]), float(values["beta[1]"]))
                if ok
                else None
            )
        fitted = state.values["garch"]
        if fitted is None:
            return math.nan
        variance = _garch_forecast(book[-252:], *fitted)
        return math.sqrt(max(variance, 0.0)) / 100 * math.sqrt(TRADING_DAYS)

    def apply(
        self,
        view: DataView,
        target: TargetPortfolio,
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        p = params_as(params, VolTargetParams)
        weights = dict(target.weights)
        if not weights:
            ctx.trace["vol_target.scale"] = 1.0
            return target
        vol = math.nan
        source = "EWMA"
        if p.estimator == "garch":
            vol = self._garch_vol(view, weights, p, state)
            source = "GARCH"
        if not (math.isfinite(vol) and vol > 0):
            vol = portfolio_vol(view, weights, p.vol_lookback, p.ewma_lambda)
            source = "EWMA"
        if not (math.isfinite(vol) and vol > 0):
            ctx.trace["vol_target.scale"] = 1.0
            note = "vol target: volatility unknown, unscaled"
            return adjust(target, weights, dict.fromkeys(weights, note))
        gross = target.gross
        scale = min(p.target_vol / vol, p.max_leverage / gross)
        ctx.trace["vol_target.ex_ante"] = vol
        ctx.trace["vol_target.scale"] = scale
        scaled: dict[str, float] = {}
        notes: dict[str, str] = {}
        for symbol, w in weights.items():
            value = w * scale
            clipped = max(-1.0, min(1.0, value))
            scaled[symbol] = clipped
            notes[symbol] = (
                f"vol target: ex-ante {vol:.1%} ({source}) -> x {scale:.2f} "
                f"(target {p.target_vol:.0%}, cap {p.max_leverage:g}x)"
            )
            if clipped != value:
                notes[symbol] += ", clipped to 100%"
        return adjust(target, scaled, notes)
