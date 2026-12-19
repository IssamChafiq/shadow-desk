"""Position caps: a maximum weight per symbol and, optionally, per asset class."""

from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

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
Every model is wrong some of the time, and concentration turns one wrong call
into a large loss. A position cap is the simplest guard: no symbol may exceed a
fixed share of the account, 25 % by default, whatever the strategies want.
Optional caps per asset class (equity, bonds, commodities, credit, real estate)
stop several correlated symbols from adding up to one large bet. The excess is
left in cash, not handed to other positions: redistributing it would silently
change the strategy's decisions. Caps apply to absolute weights, so shorts are
capped too.
"""


class PositionCapsParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_weight: float = Field(
        default=0.25, gt=0, le=1.0, description="Largest |weight| of any one symbol"
    )
    class_caps: dict[str, float] = Field(
        default_factory=dict,
        description='Largest gross weight per asset class, e.g. {"commodity": 0.2}',
    )
    asset_classes: dict[str, str] = Field(
        default_factory=dict,
        description="Symbol -> asset class; filled from config/asset_classes.yaml when empty",
    )


@register_overlay
class PositionCaps:
    meta: ClassVar[OverlayMeta] = OverlayMeta(
        id="position_caps",
        name="Position caps",
        stage="portfolio",
        summary="At most 25 % per symbol (and optional caps per asset class); excess to cash.",
        rationale_md=RATIONALE,
        rules_md=(
            "After every close: each |weight| above `max_weight` is cut to it. Then, for "
            "each class in `class_caps`, if the gross weight of its symbols exceeds the cap, "
            "they are all scaled down pro rata to it. Symbols without a class are only "
            "subject to the symbol cap. The excess stays in cash."
        ),
    )
    Params: ClassVar[type[BaseModel]] = PositionCapsParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return 0

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def apply(
        self,
        view: DataView,
        target: TargetPortfolio,
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        p = params_as(params, PositionCapsParams)
        weights = dict(target.weights)
        notes: dict[str, str] = {}
        for symbol, w in weights.items():
            if abs(w) > p.max_weight:
                weights[symbol] = p.max_weight if w > 0 else -p.max_weight
                notes[symbol] = f"capped at {p.max_weight:.0%} per symbol (wanted {w:.1%})"
        for cls, cap in sorted(p.class_caps.items()):
            members = [s for s in weights if p.asset_classes.get(s) == cls]
            gross = sum(abs(weights[s]) for s in members)
            if gross > cap:
                factor = cap / gross
                for s in members:
                    weights[s] *= factor
                    note = f"{cls} capped at {cap:.0%} gross (was {gross:.1%}): x {factor:.2f}"
                    notes[s] = f"{notes[s]}; {note}" if s in notes else note
        ctx.trace["position_caps.capped"] = float(len(notes))
        return adjust(target, weights, notes)
