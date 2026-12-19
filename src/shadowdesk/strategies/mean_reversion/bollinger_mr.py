"""Bollinger band mean reversion, only in ranging markets."""

from __future__ import annotations

import math
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies import indicators
from shadowdesk.strategies.mean_reversion._slots import SlotBook
from shadowdesk.strategies.sdk import (
    Reference,
    StrategyMeta,
    StrategyState,
    params_as,
    register_strategy,
)

RATIONALE = """\
Bollinger bands surround a 20-session moving average at two standard deviations
on each side. In a market that moves sideways, a close below the lower band is
an unusually stretched move that tends to snap back towards the average, the
middle band. In a trending market the same signal is a trap: prices can "walk
the band" for weeks.

That is why this strategy only trades when the Average Directional Index is
below 20, the conventional threshold for a ranging, trendless market. A
rising ADX signals a strengthening trend, which is exactly when mean reversion
fails.

The exit is the middle band: once the price is back at its average, the
stretch has gone and so has the reason for the trade. Each position takes a
fixed slot of 1/N of the account. An optional time stop limits how long a
position may wait for the reversion; it is off by default, as in the
classic rule.
"""


class BollingerMrParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    window: int = Field(default=20, ge=3, le=250, description="Band window (sessions)")
    k: float = Field(default=2.0, gt=0, le=5, description="Band width in standard deviations")
    adx_window: int = Field(default=14, ge=2, le=100, description="ADX window (sessions)")
    adx_max: float = Field(
        default=20.0, gt=0, le=100, description="Only enter when ADX is below (ranging market)"
    )
    max_holding: int | None = Field(
        default=None, ge=1, le=250, description="Optional time stop (sessions); empty = off"
    )


@register_strategy
class BollingerMr:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="bollinger_mr",
        name="Bollinger Reversion (ranging regime)",
        family="mean_reversion",
        summary="Long below the lower band (20, 2 sigma) when ADX(14) < 20; exit at the middle.",
        rationale_md=RATIONALE,
        references=[
            Reference(authors="Bollinger, J.", year=2001, title="Bollinger on Bollinger Bands"),
            Reference(
                authors="Wilder, J. W.",
                year=1978,
                title="New Concepts in Technical Trading Systems",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="core_etf_us",
        rules_md=(
            "After every close, for each symbol (ADX is Wilder's, computed over the last "
            "10 x `adx_window` sessions):\n\n"
            "- **Flat:** enter long when close < lower band (SMA(`window`) - `k` x "
            "population std) and ADX(`adx_window`) < `adx_max`.\n"
            "- **Long:** exit when close >= the middle band (SMA(`window`)), or after "
            "`max_holding` sessions if set. No re-entry on the exit session.\n\n"
            "Each position is one slot of 1/N of equity. Long only."
        ),
        failure_modes=[
            "A range that breaks into a trend: ADX lags, so the first entries of a selloff pass.",
            "Low-volatility drifts: the bands narrow and small moves trigger entries.",
            "Without a stop, one position can stay open through a long decline.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = BollingerMrParams

    def warmup_sessions(self, params: BaseModel) -> int:
        p = params_as(params, BollingerMrParams)
        return max(p.window, 10 * p.adx_window)

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, BollingerMrParams)
        book = SlotBook.open(view, state)
        lookback = self.warmup_sessions(p)
        for symbol in view.symbols:
            entry = book.entries.get(symbol)
            if not view.has_bar(symbol):
                if entry is not None:
                    book.hold(symbol, "no price today")
                continue
            close = view.history(symbol, "close", lookback)
            mid, _, lower = indicators.bollinger(close[-p.window :], p.window, p.k)
            middle, low_band, last = float(mid[-1]), float(lower[-1]), float(close[-1])
            if not (math.isfinite(middle) and math.isfinite(low_band)):
                if entry is not None:
                    book.hold(symbol, "bands undefined today")
                else:
                    book.flat(symbol, f"insufficient history for the bands({p.window}), flat")
                continue
            book.diagnostics[symbol] = {"close": last, "band_mid": middle, "band_low": low_band}
            if entry is not None:
                if last >= middle:
                    book.exit(symbol, f"close {last:.2f} back at the middle band {middle:.2f}")
                elif p.max_holding is not None and entry.sessions >= p.max_holding:
                    book.exit(symbol, f"time stop after {entry.sessions} sessions")
                else:
                    book.hold(symbol, f"close {last:.2f} below the middle band {middle:.2f}")
                continue
            if last >= low_band:
                book.flat(symbol, f"close {last:.2f} >= lower band {low_band:.2f}: flat")
                continue
            high = view.history(symbol, "high", lookback)
            low = view.history(symbol, "low", lookback)
            adx = float(indicators.adx(high, low, close, p.adx_window)[-1])
            if not math.isfinite(adx):
                book.flat(symbol, "below the lower band but ADX undefined (short history): flat")
                continue
            book.diagnostics[symbol]["adx"] = adx
            if adx >= p.adx_max:
                book.flat(
                    symbol,
                    f"close {last:.2f} < lower band {low_band:.2f} but ADX {adx:.1f} >= "
                    f"{p.adx_max:g} (trending): flat",
                )
                continue
            book.enter(
                view,
                symbol,
                1,
                f"close {last:.2f} < lower band {low_band:.2f} and ADX {adx:.1f} < "
                f"{p.adx_max:g} (ranging)",
            )
        return book.target(view)
