"""Ready-made run configurations offered in the Lab.

A preset is only a starting point for a run request: the Lab fills the form with
it and the user may change anything before submitting. Presets name universes,
not symbols, so they follow universe updates (each run pins the version it used).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.config import STACK, OverlaySpec, SleeveSpec


class RunPreset(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    summary: str
    description_md: str
    strategy: str
    sleeves: list[SleeveSpec] = Field(default_factory=list)
    overlays: list[OverlaySpec] = Field(default_factory=list)


DESK_STACK = RunPreset(
    id="desk_stack",
    name="Desk Stack",
    summary=(
        "Trend, cross-sectional momentum and two mean-reversion sleeves, regime-gated, "
        "combined by equal risk, volatility-targeted to 10 % and capped at 25 % a symbol."
    ),
    description_md=(
        "Four sleeves that tend to win at different times:\n\n"
        "- **ts_momentum** on `core_etf_us`: trend across asset classes;\n"
        "- **xs_momentum** on `sectors_us`: the strongest sectors;\n"
        "- **rsi2_mr** on `sectors_us`: short pullbacks in an uptrend;\n"
        "- **zscore_mr** on `core_etf_us`: stretched moves back to the mean.\n\n"
        "The **regime gate** switches trend sleeves on in trending symbols (ADX > 25) and "
        "mean-reversion sleeves on in ranging ones (ADX < 20). The **ensemble** gives each "
        "sleeve the same ex-ante risk. The **volatility target** scales the book to 10 % a "
        "year, borrowing up to 2x at the cash rate plus the margin spread when it is calm. "
        "**Position caps** keep any symbol at or below 25 %.\n\n"
        "Every choice here is a hypothesis to test, not a recommendation: compare it with "
        "each sleeve alone and with the benchmark, and count the trials."
    ),
    strategy=STACK,
    sleeves=[
        SleeveSpec(strategy="ts_momentum", universe="core_etf_us"),
        SleeveSpec(strategy="xs_momentum", universe="sectors_us"),
        SleeveSpec(strategy="rsi2_mr", universe="sectors_us"),
        SleeveSpec(strategy="zscore_mr", universe="core_etf_us"),
    ],
    overlays=[
        OverlaySpec(id="regime_gate"),
        OverlaySpec(id="ensemble", params={"method": "equal_risk"}),
        OverlaySpec(id="vol_target", params={"target_vol": 0.10}),
        OverlaySpec(id="position_caps", params={"max_weight": 0.25}),
    ],
)

PRESETS: list[RunPreset] = [DESK_STACK]
