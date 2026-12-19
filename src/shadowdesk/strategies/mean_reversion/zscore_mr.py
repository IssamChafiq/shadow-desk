"""Z-score mean reversion with a time stop and an ATR stop."""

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
Over a few days, prices often overshoot: a large seller, a headline or a margin
call pushes an asset further than its news justifies, and the price drifts back
once the pressure is gone. The z-score measures that stretch: how many
standard deviations today's close sits from its 20-session average. A z-score
of -2 means the price is unusually far below its recent mean.

The strategy buys at z below -2 and sells once the price is back at or above
its average (z above 0). Two exits protect it when the overshoot is not
temporary. A time stop closes the trade after 10 sessions ("dead money": the
expected bounce did not come). A protective stop three average true ranges
below the entry price closes it if the fall keeps going, which is how a
genuine repricing looks.

The rules run on free daily data, with holding periods of days. Each position
takes a fixed slot of 1/N of the account, so a new entry never resizes the
others. The short side mirrors the rules and is off unless enabled.
"""


class ZscoreMrParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    window: int = Field(default=20, ge=3, le=250, description="Mean and std window (sessions)")
    entry_z: float = Field(default=2.0, gt=0, le=5, description="Enter when |z| exceeds this")
    exit_z: float = Field(
        default=0.0, ge=-2, le=2, description="Exit a long when z rises above this (mirrored)"
    )
    max_holding: int = Field(default=10, ge=1, le=250, description="Time stop (sessions)")
    atr_window: int = Field(default=14, ge=2, le=100, description="ATR window (sessions)")
    atr_mult: float = Field(
        default=3.0, gt=0, le=20, description="Stop distance from the entry, in ATRs"
    )
    short: bool = Field(
        default=False, description="Also short at z above +entry_z (the run must allow shorting)"
    )


@register_strategy
class ZscoreMr:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="zscore_mr",
        name="Z-Score Mean Reversion",
        family="mean_reversion",
        summary="Long when z(20) < -2; exit at z > 0, after 10 sessions or at a 3 ATR stop.",
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Chan, E.",
                year=2013,
                title="Algorithmic Trading: Winning Strategies and Their Rationale",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="core_etf_us",
        can_short=True,
        rules_md=(
            "After every close, for each symbol: z = (close - SMA(`window`)) / std(`window`) "
            "(population std).\n\n"
            "- **Flat:** enter long when z < -`entry_z` (short when z > +`entry_z` if "
            "`short` is on). The stop is set at entry close - `atr_mult` x ATR(`atr_window`) "
            "(mirrored for shorts).\n"
            "- **Long:** exit when z > `exit_z`, when the close falls to the stop, or after "
            "`max_holding` sessions. No re-entry on the exit session.\n\n"
            "Each position is one slot of 1/N of equity. Stops are checked on closes and "
            "filled at the next open."
        ),
        failure_modes=[
            "Strong trends: a falling asset keeps making new lows and hits the stop.",
            "Regime changes (a crash) look like an opportunity at z = -2.",
            "Many small wins and a few large losses: the win rate flatters it.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = ZscoreMrParams

    def warmup_sessions(self, params: BaseModel) -> int:
        p = params_as(params, ZscoreMrParams)
        return max(p.window, 10 * p.atr_window)

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def requires_short(self, params: BaseModel) -> bool:
        return params_as(params, ZscoreMrParams).short

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, ZscoreMrParams)
        book = SlotBook.open(view, state)
        lookback = self.warmup_sessions(p)
        for symbol in view.symbols:
            entry = book.entries.get(symbol)
            if not view.has_bar(symbol):
                if entry is not None:
                    book.hold(symbol, "no price today")
                continue
            close = view.history(symbol, "close", lookback)
            z = float(indicators.zscore(close[-p.window :], p.window)[-1])
            if len(close) < p.window or not math.isfinite(z):
                if entry is not None:
                    book.hold(symbol, "z-score undefined today")
                else:
                    book.flat(symbol, f"insufficient history for z({p.window}), flat")
                continue
            last = float(close[-1])
            book.diagnostics[symbol] = {"z": z, "close": last}
            if entry is not None:
                book.diagnostics[symbol]["stop"] = entry.stop
                side = entry.side
                reverted = z > p.exit_z if side > 0 else z < -p.exit_z
                stopped = last <= entry.stop if side > 0 else last >= entry.stop
                if reverted:
                    book.exit(symbol, f"z {z:.2f} back past {side * p.exit_z:+.2f}")
                elif stopped:
                    book.exit(symbol, f"close {last:.2f} hit the ATR stop {entry.stop:.2f}")
                elif entry.sessions >= p.max_holding:
                    book.exit(symbol, f"time stop after {entry.sessions} sessions (z {z:.2f})")
                else:
                    book.hold(symbol, f"z {z:.2f}, waiting for the reversion")
                continue
            side = 1 if z < -p.entry_z else (-1 if p.short and z > p.entry_z else 0)
            if side == 0:
                book.flat(symbol, f"z {z:.2f} within +-{p.entry_z:g}: flat")
                continue
            high = view.history(symbol, "high", lookback)
            low = view.history(symbol, "low", lookback)
            atr = float(indicators.atr(high, low, close, p.atr_window)[-1])
            if not math.isfinite(atr):
                book.flat(symbol, f"z {z:.2f} but ATR undefined (short history): flat")
                continue
            stop = last - side * p.atr_mult * atr
            book.diagnostics[symbol] |= {"atr": atr, "stop": stop}
            book.enter(
                view,
                symbol,
                side,
                f"z {z:.2f} {'<' if side > 0 else '>'} {-side * p.entry_z:+g} (stop {stop:.2f})",
                stop,
            )
        return book.target(view)
