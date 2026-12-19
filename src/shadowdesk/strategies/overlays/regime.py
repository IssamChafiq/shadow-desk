"""Regime gate: trend sleeves in trending markets, mean reversion in ranging ones."""

from __future__ import annotations

import math
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies import indicators
from shadowdesk.strategies.overlays.sdk import (
    OverlayContext,
    OverlayMeta,
    adjust,
    register_overlay,
)
from shadowdesk.strategies.sdk import Family, Reference, StrategyState, params_as

#: Sleeves that need a trend to work, and sleeves that need its absence.
TREND_FAMILIES: frozenset[Family] = frozenset({"trend", "momentum"})
RANGE_FAMILIES: frozenset[Family] = frozenset({"mean_reversion"})

RATIONALE = """\
Trend rules and mean-reversion rules are bets on opposite market behaviour. A
trend follower profits when moves persist; a mean reverter profits when they
fade. Running both all the time means one of them is usually fighting the
market. The regime gate uses the Average Directional Index of each symbol to
decide which one may hold it: above 25 the symbol is trending, so trend and
momentum sleeves may hold it; below 20 it is ranging, so mean-reversion sleeves
may. Between 20 and 25 nothing changes: this hysteresis stops the gate from
flickering on and off around a single threshold. Allocation and pairs sleeves
are not gated. A rising ADX is a strengthening trend, exactly when mean
reversion fails.
"""


class RegimeGateParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    adx_window: int = Field(default=14, ge=2, le=100, description="ADX window (sessions)")
    trend_above: float = Field(
        default=25.0, gt=0, le=100, description="ADX above this: trending (trend sleeves on)"
    )
    range_below: float = Field(
        default=20.0, gt=0, le=100, description="ADX below this: ranging (mean reversion on)"
    )

    @model_validator(mode="after")
    def _band(self) -> Self:
        if self.range_below >= self.trend_above:
            raise ValueError("range_below must be below trend_above (the neutral zone)")
        return self


@register_overlay
class RegimeGate:
    meta: ClassVar[OverlayMeta] = OverlayMeta(
        id="regime_gate",
        name="Regime gate (ADX)",
        stage="sleeve",
        summary="Trend sleeves on when ADX(14) > 25, mean-reversion sleeves when < 20, per symbol.",
        rationale_md=RATIONALE,
        rules_md=(
            "For each sleeve and each of its symbols, after every close: ADX(`adx_window`) "
            "over the last 10 x `adx_window` sessions. ADX > `trend_above` sets the regime "
            "to **trending**, ADX < `range_below` to **ranging**; in between the regime "
            "is unchanged (it starts undecided). Trend and momentum sleeves keep a weight "
            "only in a trending regime, mean-reversion sleeves only in a ranging one. "
            "Allocation and stat-arb sleeves pass unchanged."
        ),
        references=[
            Reference(
                authors="Wilder, J. W.",
                year=1978,
                title="New Concepts in Technical Trading Systems",
            ),
        ],
    )
    Params: ClassVar[type[BaseModel]] = RegimeGateParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return 10 * params_as(params, RegimeGateParams).adx_window

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState({"regime": {}})

    def apply(
        self,
        view: DataView,
        target: TargetPortfolio,
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        p = params_as(params, RegimeGateParams)
        sleeve = ctx.sleeve
        if sleeve is None:
            raise ValueError("regime_gate is a sleeve-stage overlay")
        needs = (
            "trending"
            if sleeve.family in TREND_FAMILIES
            else "ranging"
            if sleeve.family in RANGE_FAMILIES
            else None
        )
        if needs is None:
            return target
        lookback = 10 * p.adx_window
        adx = indicators.adx_last(
            view.matrix("high", lookback),
            view.matrix("low", lookback),
            view.matrix("close", lookback),
            p.adx_window,
        ).tolist()
        regimes: dict[str, str] = state.values["regime"]
        for symbol, value in zip(view.symbols, adx, strict=True):
            if math.isfinite(value) and value > p.trend_above:
                regimes[symbol] = "trending"
            elif math.isfinite(value) and value < p.range_below:
                regimes[symbol] = "ranging"
        on = sum(1 for s in view.symbols if regimes.get(s) == needs)
        ctx.trace[f"regime.{sleeve.label}.on"] = on / len(view.symbols)
        weights = dict(target.weights)
        notes: dict[str, str] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        for symbol, value in zip(view.symbols, adx, strict=True):
            if math.isfinite(value):
                diagnostics[symbol] = {"adx": value}
            if symbol not in weights:
                continue
            regime = regimes.get(symbol, "undecided")
            if regime != needs:
                del weights[symbol]
                adx_text = f"ADX {value:.1f}" if math.isfinite(value) else "ADX undefined"
                notes[symbol] = f"regime gate: {adx_text}, {regime}: {sleeve.family} sleeve off"
        return adjust(target, weights, notes, diagnostics)
