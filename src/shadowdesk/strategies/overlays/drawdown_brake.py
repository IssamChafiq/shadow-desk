"""Drawdown brake: halve exposure in a deep drawdown, restore it after recovery."""

from __future__ import annotations

import math
from typing import ClassVar, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.overlays.sdk import (
    OverlayContext,
    OverlayMeta,
    adjust,
    register_overlay,
)
from shadowdesk.strategies.sdk import StrategyState, params_as

RATIONALE = """\
A drawdown brake cuts risk after large losses: when the book is more than 15 %
below its peak, exposure is halved, and it is restored once the drawdown is back
under 5 %. It limits the damage of a strategy that has stopped working, at the
cost of missing part of the rebound when the losses were only bad luck. It is
path-dependent by nature, which is why it is off by default and labelled as
such. To stay independent of the engine, the drawdown is measured on the
target-implied NAV: a frictionless equity curve rebuilt from the stack's own
final weights and each session's close-to-close returns. It approximates the
account's drawdown, without costs or fill timing.
"""


class DrawdownBrakeParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    threshold: float = Field(
        default=0.15, gt=0, lt=1, description="Brake when the drawdown exceeds this"
    )
    recover_below: float = Field(
        default=0.05, ge=0, lt=1, description="Release when the drawdown is back under this"
    )
    factor: float = Field(default=0.5, gt=0, lt=1, description="Exposure kept while braking")

    @model_validator(mode="after")
    def _band(self) -> Self:
        if self.recover_below >= self.threshold:
            raise ValueError("recover_below must be below threshold")
        return self


@register_overlay
class DrawdownBrake:
    meta: ClassVar[OverlayMeta] = OverlayMeta(
        id="drawdown_brake",
        name="Drawdown brake",
        stage="portfolio",
        summary="Halve exposure past a 15 % drawdown of the target-implied NAV; path-dependent.",
        rationale_md=RATIONALE,
        rules_md=(
            "After every close: NAV x= 1 + sum of yesterday's final weights x today's "
            "close-to-close returns (adjusted, no costs). Drawdown = 1 - NAV / peak NAV. "
            "Start braking when it exceeds `threshold`; stop once it is below "
            "`recover_below`. While braking every weight is multiplied by `factor`."
        ),
        path_dependent=True,
    )
    Params: ClassVar[type[BaseModel]] = DrawdownBrakeParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return 0

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState({"nav": 1.0, "peak": 1.0, "weights": {}, "braking": False})

    def apply(
        self,
        view: DataView,
        target: TargetPortfolio,
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        p = params_as(params, DrawdownBrakeParams)
        held: dict[str, float] = state.values["weights"]
        if held:
            symbols = list(held)
            closes = view.matrix("close", 2, symbols=symbols)
            if len(closes) == 2:
                with np.errstate(divide="ignore", invalid="ignore"):
                    moves = closes[1] / closes[0] - 1.0
                day = sum(
                    held[s] * float(m)
                    for s, m in zip(symbols, moves, strict=True)
                    if math.isfinite(m)
                )
                state.values["nav"] *= 1.0 + day
        nav = state.values["nav"]
        state.values["peak"] = peak = max(state.values["peak"], nav)
        drawdown = 1.0 - nav / peak
        if not state.values["braking"] and drawdown > p.threshold:
            state.values["braking"] = True
        elif state.values["braking"] and drawdown < p.recover_below:
            state.values["braking"] = False
        braking = state.values["braking"]
        ctx.trace["drawdown_brake.drawdown"] = drawdown
        ctx.trace["drawdown_brake.on"] = 1.0 if braking else 0.0
        weights = dict(target.weights)
        notes: dict[str, str] = {}
        if braking:
            for symbol in weights:
                weights[symbol] *= p.factor
                notes[symbol] = (
                    f"drawdown brake: target-implied NAV {drawdown:.1%} below its peak -> "
                    f"x {p.factor:g}"
                )
        state.values["weights"] = {s: w for s, w in weights.items() if w != 0.0}
        return adjust(target, weights, notes)
