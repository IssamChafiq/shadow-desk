"""Stops: an ATR trailing stop and an optional time stop on every entry of a sleeve."""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies import indicators
from shadowdesk.strategies.overlays.sdk import (
    OverlayContext,
    OverlayMeta,
    adjust,
    register_overlay,
)
from shadowdesk.strategies.sdk import StrategyState, params_as, state_dataclass

RATIONALE = """\
A strategy's own exit can come too late: a trend rule waits for its moving
averages to cross, a monthly rule waits for the end of the month. A trailing
stop caps how much of an open gain, or of the capital, one position may give
back. It trails the best close since entry by a multiple of the Average True
Range, so it sits wider on volatile assets and tighter on calm ones. A time
stop closes positions that have gone nowhere for too long. Once a stop fires,
the sleeve stays out of that symbol until its own rule exits, so the stop is
not immediately undone by the next decision. Stops are checked on closes and
filled at the next open, like every other order: on daily data a gap can
still go through the stop.
"""


@state_dataclass
@dataclass(slots=True)
class _Entry:
    side: int
    entered_on: dt.date
    best: float
    """Highest close since entry (lowest for a short)."""
    sessions: int = 0
    stopped: str | None = None


class StopsParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    atr_window: int = Field(default=14, ge=2, le=100, description="ATR window (sessions)")
    atr_mult: float = Field(
        default=3.0, gt=0, le=20, description="Stop distance from the best close, in ATRs"
    )
    max_holding: int | None = Field(
        default=None, ge=1, le=1000, description="Optional time stop (sessions); empty = off"
    )


@register_overlay
class Stops:
    meta: ClassVar[OverlayMeta] = OverlayMeta(
        id="stops",
        name="Trailing and time stops",
        stage="sleeve",
        summary="ATR(14) x 3 trailing stop on every entry, plus an optional time stop.",
        rationale_md=RATIONALE,
        rules_md=(
            "For each sleeve and symbol with a non-zero weight, after every close: track "
            "the best close since the entry decision. Stop when the close falls to best - "
            "`atr_mult` x ATR(`atr_window`) (mirrored for shorts), or after `max_holding` "
            "sessions if set. A stopped symbol stays flat in that sleeve until the sleeve's "
            "own weight returns to zero or changes side."
        ),
        path_dependent=True,
    )
    Params: ClassVar[type[BaseModel]] = StopsParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return 10 * params_as(params, StopsParams).atr_window

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState({"entries": {}})

    def apply(
        self,
        view: DataView,
        target: TargetPortfolio,
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        p = params_as(params, StopsParams)
        entries: dict[str, _Entry] = state.values["entries"]
        weights = dict(target.weights)
        notes: dict[str, str] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        for symbol in list(entries):
            w = weights.get(symbol, 0.0)
            if w == 0.0 or (w > 0) != (entries[symbol].side > 0):
                del entries[symbol]  # the sleeve exited or flipped: re-arm
        lookback = 10 * p.atr_window
        for symbol, w in target.weights.items():
            close = view.latest(symbol)
            entry = entries.get(symbol)
            if entry is None:
                if math.isfinite(close):
                    entries[symbol] = _Entry(1 if w > 0 else -1, view.as_of, close)
                continue
            entry.sessions += 1
            if entry.stopped is None and math.isfinite(close):
                entry.best = max(entry.best, close) if entry.side > 0 else min(entry.best, close)
                atr = float(
                    indicators.atr(
                        view.history(symbol, "high", lookback),
                        view.history(symbol, "low", lookback),
                        view.history(symbol, "close", lookback),
                        p.atr_window,
                    )[-1]
                )
                if math.isfinite(atr):
                    level = entry.best - entry.side * p.atr_mult * atr
                    diagnostics[symbol] = {"stop": level, "atr": atr}
                    hit = close <= level if entry.side > 0 else close >= level
                    if hit:
                        entry.stopped = f"trailing stop: close {close:.2f} through {level:.2f}"
                if (
                    entry.stopped is None
                    and p.max_holding is not None
                    and entry.sessions >= p.max_holding
                ):
                    entry.stopped = f"time stop after {entry.sessions} sessions"
            if entry.stopped is not None:
                del weights[symbol]
                notes[symbol] = f"{entry.stopped} (since {entry.entered_on}): flat"
        if ctx.sleeve is not None:
            ctx.trace[f"stops.{ctx.sleeve.label}.stopped"] = float(
                sum(1 for e in entries.values() if e.stopped is not None)
            )
        return adjust(target, weights, notes, diagnostics)
