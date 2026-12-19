"""RSI(2) mean reversion in an uptrend (Connors & Alvarez)."""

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
A two-session RSI is an extremely short-term gauge of selling pressure: below
10, the last couple of sessions were almost all down moves. Connors and
Alvarez observed that in liquid equity indices and ETFs such sharp, short
pullbacks tend to be followed by a bounce within days, as liquidity providers
who absorbed the selling unwind and dip buyers step in.

The 200-session moving average filter is the crucial part. The strategy only
buys pullbacks when the long-term trend is up (close above SMA(200)), because
a two-day drop inside a bear market is far more likely to be the start of a
larger decline. It sells into strength once RSI(2) rises above 50, or after
five sessions if the bounce never comes.

Trades are short and frequent, so costs matter: a few basis points of
slippage per trade add up quickly, and the edge documented on older data has
shrunk as the pattern became well known. On sector ETFs each position takes a
fixed slot of 1/N of the account. There is no price stop, by design of the
original rules; the trend filter and the time stop are the risk controls.
"""


class Rsi2MrParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rsi_window: int = Field(default=2, ge=2, le=30, description="RSI window (sessions)")
    entry_below: float = Field(default=10.0, gt=0, lt=50, description="Enter when RSI is below")
    exit_above: float = Field(default=50.0, gt=0, lt=100, description="Exit when RSI is above")
    trend_window: int = Field(
        default=200, ge=2, le=400, description="Only buy above this moving average (sessions)"
    )
    max_holding: int = Field(default=5, ge=1, le=100, description="Time stop (sessions)")


@register_strategy
class Rsi2Mr:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="rsi2_mr",
        name="RSI(2) Pullback",
        family="mean_reversion",
        summary="Long when RSI(2) < 10 and close > SMA(200); exit at RSI(2) > 50 or 5 sessions.",
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Connors, L. & Alvarez, C.",
                year=2009,
                title="Short Term Trading Strategies That Work",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="sectors_us",
        rules_md=(
            "After every close, for each symbol (RSI is Wilder's, computed over the last "
            "10 x `rsi_window` + 1 closes):\n\n"
            "- **Flat:** enter long when RSI(`rsi_window`) < `entry_below` and close > "
            "SMA(`trend_window`).\n"
            "- **Long:** exit when RSI > `exit_above` or after `max_holding` sessions. "
            "No re-entry on the exit session.\n\n"
            "Each position is one slot of 1/N of equity. Long only."
        ),
        failure_modes=[
            "Sharp breaks of the uptrend: the first leg down looks like a pullback.",
            "Costs: many short trades, each paying commission and slippage.",
            "Crowding: the pattern is widely known, and its edge has decayed.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = Rsi2MrParams

    def warmup_sessions(self, params: BaseModel) -> int:
        p = params_as(params, Rsi2MrParams)
        return max(p.trend_window, 10 * p.rsi_window + 1)

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, Rsi2MrParams)
        book = SlotBook.open(view, state)
        lookback = self.warmup_sessions(p)
        for symbol in view.symbols:
            entry = book.entries.get(symbol)
            if not view.has_bar(symbol):
                if entry is not None:
                    book.hold(symbol, "no price today")
                continue
            close = view.history(symbol, "close", lookback)
            rsi = float(indicators.rsi(close[-(10 * p.rsi_window + 1) :], p.rsi_window)[-1])
            trend = indicators.last_sma(close, p.trend_window)
            last = float(close[-1])
            if not (math.isfinite(rsi) and math.isfinite(trend)):
                if entry is not None:
                    book.hold(symbol, "indicators undefined today")
                else:
                    book.flat(symbol, f"insufficient history for SMA({p.trend_window}), flat")
                continue
            book.diagnostics[symbol] = {"rsi": rsi, "sma_trend": trend, "close": last}
            label = f"RSI({p.rsi_window}) {rsi:.1f}"
            if entry is not None:
                if rsi > p.exit_above:
                    book.exit(symbol, f"{label} > {p.exit_above:g}")
                elif entry.sessions >= p.max_holding:
                    book.exit(symbol, f"time stop after {entry.sessions} sessions ({label})")
                else:
                    book.hold(symbol, f"{label}, waiting for the bounce")
                continue
            if rsi < p.entry_below and last > trend:
                book.enter(
                    view,
                    symbol,
                    1,
                    f"{label} < {p.entry_below:g} and close {last:.2f} > "
                    f"SMA({p.trend_window}) {trend:.2f}",
                )
            elif rsi < p.entry_below:
                book.flat(
                    symbol,
                    f"{label} < {p.entry_below:g} but close {last:.2f} <= "
                    f"SMA({p.trend_window}) {trend:.2f} (downtrend): flat",
                )
            else:
                book.flat(symbol, f"{label} >= {p.entry_below:g}: flat")
        return book.target(view)
