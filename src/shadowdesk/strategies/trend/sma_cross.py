"""SMA crossover: long when the fast moving average is above the slow one."""

from __future__ import annotations

from typing import ClassVar, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.sdk import (
    Reference,
    StrategyMeta,
    StrategyState,
    params_as,
    register_strategy,
)

RATIONALE = """\
Prices tend to move in persistent trends: news is absorbed gradually, investors
herd, and large funds adjust positions over weeks rather than days. A moving
average smooths away daily noise and shows the direction of the trend. When the
50-session average sits above the 200-session average, recent prices are higher
than the longer history, so the trend is up and the strategy holds the asset.
When the fast average falls below, it steps aside into cash.

The appeal is not higher returns in strong bull markets, where it usually lags
buy-and-hold because it enters late and exits late. The appeal is avoiding part
of long bear markets, which cuts the deepest drawdowns. The price is whipsaw:
in sideways markets the averages cross back and forth and every crossing pays
trading costs.

Studied on the Dow Jones index since the late 1800s by Brock, Lakonishok and
LeBaron, and popularised for asset allocation by Faber with a 10-month rule.
It is the classic baseline every other trend strategy should beat after costs.
Signals use point-in-time adjusted prices, so dividends and splits do not
create false crossings. Symbols in signal share the capital equally.
"""


class SmaCrossParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fast: int = Field(default=50, ge=2, le=250, description="Fast moving-average length (sessions)")
    slow: int = Field(
        default=200, ge=3, le=500, description="Slow moving-average length (sessions)"
    )

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.fast >= self.slow:
            raise ValueError("fast must be shorter than slow")
        return self


@register_strategy
class SmaCross:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="sma_cross",
        name="SMA Crossover",
        family="trend",
        summary=(
            "Long when SMA(50) is above SMA(200), flat otherwise; "
            "equal weight across symbols in signal."
        ),
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Brock, W., Lakonishok, J. & LeBaron, B.",
                year=1992,
                title=(
                    "Simple Technical Trading Rules and the Stochastic Properties of Stock Returns"
                ),
            ),
            Reference(
                authors="Faber, M. T.",
                year=2007,
                title="A Quantitative Approach to Tactical Asset Allocation",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="core_etf_us",
        rules_md=(
            "After every close, for each symbol: compute SMA(fast) and SMA(slow) of the "
            "point-in-time adjusted closes. The symbol is **in signal** when SMA(fast) > "
            "SMA(slow). Symbols in signal share the capital equally; the others are flat. "
            "A symbol with fewer than `slow` sessions of history stays flat."
        ),
        failure_modes=[
            "V-shaped recoveries: it exits late and re-enters late.",
            "Sideways markets: the averages cross back and forth and every crossing pays costs.",
            "Equal weighting resizes every position when one symbol enters or leaves.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = SmaCrossParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return params_as(params, SmaCrossParams).slow

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, SmaCrossParams)
        reasons: dict[str, str] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        in_signal: list[str] = []
        closes = view.matrix("close", p.slow)  # sessions x symbols, point-in-time adjusted
        available = np.isfinite(closes).sum(axis=0).tolist()
        fast_sma = closes[-p.fast :].mean(axis=0).tolist()
        slow_sma = closes.mean(axis=0).tolist()
        last = closes[-1].tolist()
        for j, symbol in enumerate(view.symbols):
            if available[j] < p.slow:
                reasons[symbol] = f"insufficient history: {available[j]}/{p.slow} sessions, flat"
                continue
            fast, slow = fast_sma[j], slow_sma[j]
            diagnostics[symbol] = {"sma_fast": fast, "sma_slow": slow, "close": last[j]}
            if fast > slow:
                in_signal.append(symbol)
            else:
                reasons[symbol] = f"SMA({p.fast}) {fast:.2f} <= SMA({p.slow}) {slow:.2f}: flat"

        weight = 1.0 / len(in_signal) if in_signal else 0.0
        for symbol in in_signal:
            d = diagnostics[symbol]
            reasons[symbol] = (
                f"SMA({p.fast}) {d['sma_fast']:.2f} > SMA({p.slow}) {d['sma_slow']:.2f}: "
                f"long {weight:.1%} (1 of {len(in_signal)} in signal)"
            )
        return TargetPortfolio(
            as_of=view.as_of,
            weights={s: weight for s in in_signal},
            reasons=reasons,
            diagnostics=diagnostics,
        )
