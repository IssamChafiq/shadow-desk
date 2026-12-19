"""Dual momentum: the stronger of US and international equity, or bonds."""

from __future__ import annotations

import math
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.data.symbols import normalize_symbol
from shadowdesk.strategies.schedule import mark_rebalanced, monthly_due
from shadowdesk.strategies.sdk import (
    Reference,
    StrategyMeta,
    StrategyState,
    params_as,
    register_strategy,
)

RATIONALE = """\
Dual momentum combines the two kinds of momentum in one monthly decision.
Relative momentum picks the stronger of two equity markets, US and
international, by their trailing 12-month return. Absolute momentum then asks
whether that winner beat Treasury bills over the same year. If it did, the
strategy holds it; if not, equities as a whole are in a downtrend and it moves
everything into intermediate-term bonds.

Antonacci's argument is that relative momentum alone keeps you invested in the
"least bad" market during a crash, while absolute momentum alone ignores which
market is leading. Together they aim to capture most of the equity premium
while sidestepping long bear markets such as 2008, when the absolute filter
moved to bonds.

The whole portfolio sits in one asset at a time, so the result depends heavily
on a few monthly switches. Here the Treasury-bill hurdle is SHY (1-3 year
Treasuries), the closest proxy in the free daily data; true bills would set a
slightly lower bar. The four roles are parameters, so other markets can be
tested, but changing them is a new research family.
"""


def _symbol(value: str) -> str:
    return normalize_symbol(value)


class DualMomentumParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    us_equity: str = Field(default="SPY", description="US equity market (relative momentum)")
    intl_equity: str = Field(default="EFA", description="International equity market")
    tbills: str = Field(default="SHY", description="Cash proxy: the absolute momentum hurdle")
    bonds: str = Field(default="IEF", description="Safe asset held when equities trend down")
    lookback: int = Field(default=252, ge=2, le=504, description="Momentum lookback in sessions")

    _normalize = field_validator("us_equity", "intl_equity", "tbills", "bonds")(_symbol)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        roles = [self.us_equity, self.intl_equity, self.tbills, self.bonds]
        if len(set(roles)) != len(roles):
            raise ValueError("the four roles must be different symbols")
        return self


@register_strategy
class DualMomentum:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="dual_momentum",
        name="Dual Momentum",
        family="allocation",
        summary=(
            "Hold the better of US and international equity if it beats T-bills over "
            "12 months, else bonds; monthly."
        ),
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Antonacci, G.",
                year=2014,
                title="Dual Momentum Investing: An Innovative Strategy for Higher Returns "
                "with Lower Risk",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="dual_momentum_us",
        rules_md=(
            "On the first session of each month, with `lookback` sessions of history for "
            "the three momentum roles:\n\n"
            "1. Pick the equity role (`us_equity` or `intl_equity`) with the higher "
            "trailing return.\n"
            "2. If its return beats the `tbills` return, hold it at 100 %.\n"
            "3. Otherwise hold `bonds` at 100 %.\n\n"
            "Other symbols in the run are ignored."
        ),
        failure_modes=[
            "Fast crashes (2020): the 12-month signal switches after most of the damage.",
            "Whipsaw near the hurdle: switching back and forth at the start of each month.",
            "Bonds and stocks falling together (2022) leave no safe asset.",
            "Fully concentrated in one asset, so outcomes hinge on a few switches.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = DualMomentumParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return params_as(params, DualMomentumParams).lookback + 1

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def required_symbols(self, params: BaseModel) -> list[str]:
        p = params_as(params, DualMomentumParams)
        return [p.us_equity, p.intl_equity, p.tbills, p.bonds]

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, DualMomentumParams)
        missing = [s for s in self.required_symbols(p) if s not in view.symbols]
        if missing:
            raise ValueError(f"dual_momentum needs {', '.join(missing)} in the run")
        if not monthly_due(view, state):
            return TargetPortfolio.keep(view.as_of)
        returns: dict[str, float] = {}
        for symbol in (p.us_equity, p.intl_equity, p.tbills):
            col = view.history(symbol, "close", p.lookback + 1)
            start, end = float(col[0]), float(col[-1])
            if len(col) < p.lookback + 1 or not (math.isfinite(start) and math.isfinite(end)):
                return TargetPortfolio(
                    view.as_of,
                    {},
                    {symbol: f"insufficient history for {symbol}: waiting, flat"},
                )
            returns[symbol] = end / start - 1.0
        if returns[p.us_equity] >= returns[p.intl_equity]:
            best, other = p.us_equity, p.intl_equity
        else:
            best, other = p.intl_equity, p.us_equity
        r_best, r_other, r_cash = returns[best], returns[other], returns[p.tbills]
        diagnostics: dict[str, dict[str, float]] = {
            s: {"momentum": r, "close": view.latest(s)} for s, r in returns.items()
        }
        if view.has_bar(p.bonds):  # a NaN diagnostic would never compare equal to itself
            diagnostics[p.bonds] = {"close": view.latest(p.bonds)}
        relative = f"{best} {r_best:+.1%} > {other} {r_other:+.1%}"
        if r_best > r_cash:
            hold = best
            reason = f"{relative} and beats {p.tbills} {r_cash:+.1%}: hold {best} 100%"
        else:
            hold = p.bonds
            reason = (
                f"{relative} but not above {p.tbills} {r_cash:+.1%}: "
                f"equities trend down, hold {p.bonds} 100%"
            )
        if not view.has_bar(hold):
            return TargetPortfolio(view.as_of, {}, {hold: f"no price for {hold} today: flat"})
        reasons = {hold: reason}
        for symbol in {best, other, p.bonds} - {hold}:
            reasons[symbol] = f"not selected ({reason.split(':')[-1].strip()})"
        mark_rebalanced(view, state)
        return TargetPortfolio(view.as_of, {hold: 1.0}, reasons, diagnostics)
