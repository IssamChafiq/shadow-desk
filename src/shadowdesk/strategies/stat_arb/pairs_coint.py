"""Cointegrated pairs trading with a rolling Engle-Granger screen."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import ClassVar, Literal, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shadowdesk.core.dataview import DataView, FloatArray
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.data.symbols import normalize_symbol
from shadowdesk.strategies import indicators
from shadowdesk.strategies.sdk import (
    Reference,
    StrategyMeta,
    StrategyState,
    params_as,
    register_strategy,
)

RATIONALE = """\
Two prices are cointegrated when each wanders like a random walk, yet the
spread between them keeps returning to its average: two soft-drink makers
selling to the same customers, or gold and the miners that dig it. When the
spread stretches far from normal, the strategy buys the cheap leg and sells
the rich one, betting that the economic link pulls them back together.

Correlation is not enough: two prices can move together day to day and still
drift apart for years. The Engle-Granger test asks the right question, whether
the spread is stationary. Every session it re-runs on the last 252 sessions; a
pair trades only if the test's p-value is below 0.05 and the spread's
half-life, the time a deviation takes to shrink by half, is between 5 and 60
sessions, fast enough to trade and slow enough to be more than noise.

The hedge ratio comes from a rolling regression or a Kalman filter. Trades
open at a z-score beyond 2 and close near 0.5. They are cut at 4, or as soon
as the rolling p-value rises above 0.2: the relationship has broken, as Gatev,
Goetzmann and Rouwenhorst saw in pairs that never reconverged. Positions are
dollar-neutral, so the market's direction matters little; shorting is
required.
"""

PairSide = Literal[-1, 1]


def _pair(value: object) -> tuple[str, str]:
    if not isinstance(value, list | tuple) or len(value) != 2:
        raise ValueError("a pair is two symbols")
    a, b = (normalize_symbol(str(v)) for v in value)
    if a == b:
        raise ValueError(f"a pair needs two different symbols, got {a} twice")
    return a, b


class PairsCointParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    pairs: list[tuple[str, str]] = Field(
        default_factory=list,
        description="Pairs (y, x) to trade; empty = the candidate pairs of the run's universe",
    )
    formation: int = Field(
        default=252, ge=40, le=1000, description="Rolling window of the cointegration screen"
    )
    pvalue_max: float = Field(
        default=0.05, gt=0, lt=1, description="Trade only when the Engle-Granger p-value is below"
    )
    half_life_min: float = Field(default=5, ge=1, le=250, description="Shortest half-life")
    half_life_max: float = Field(default=60, ge=1, le=500, description="Longest half-life")
    hedge: Literal["ols", "kalman"] = Field(
        default="ols", description="Hedge ratio: rolling OLS or a 2-state Kalman filter"
    )
    kalman_delta: float = Field(
        default=1e-4, gt=0, lt=0.1, description="How fast the Kalman hedge ratio may drift"
    )
    entry_z: float = Field(default=2.0, gt=0, le=10, description="Open when |z| exceeds this")
    exit_z: float = Field(default=0.5, ge=0, le=10, description="Close when |z| falls below")
    stop_z: float = Field(default=4.0, gt=0, le=20, description="Cut when |z| exceeds this")
    break_pvalue: float = Field(
        default=0.2, gt=0, lt=1, description="Cut when the rolling p-value rises above (broken)"
    )
    adf_lags: int = Field(default=1, ge=0, le=10, description="Lagged differences in the ADF")

    @field_validator("pairs", mode="before")
    @classmethod
    def _pairs(cls, value: object) -> list[tuple[str, str]]:
        if not isinstance(value, list):
            raise ValueError("pairs must be a list of [y, x]")
        pairs = [_pair(v) for v in value]
        if len(set(pairs)) != len(pairs):
            raise ValueError("duplicate pairs")
        return pairs

    @model_validator(mode="after")
    def _order(self) -> Self:
        if not self.exit_z < self.entry_z < self.stop_z:
            raise ValueError("need exit_z < entry_z < stop_z")
        if self.half_life_min >= self.half_life_max:
            raise ValueError("half_life_min must be below half_life_max")
        if self.break_pvalue <= self.pvalue_max:
            raise ValueError("break_pvalue must be above pvalue_max")
        return self


@dataclass(frozen=True, slots=True)
class PairScreen:
    """Where a pair stands on one session: the statistics and the verdict."""

    y: str
    x: str
    passed: bool
    reasons: list[str]
    pvalue: float = math.nan
    tstat: float = math.nan
    beta: float = math.nan
    half_life: float = math.nan
    zscore: float = math.nan
    sessions: int = 0

    @property
    def summary(self) -> str:
        return "; ".join(self.reasons)


def screen_pair(
    y: str, x: str, log_y: FloatArray, log_x: FloatArray, p: PairsCointParams
) -> PairScreen:
    """Run the cointegration screen on the last ``formation`` log prices of a pair.

    Returns every statistic with plain reasons, for example "p = 0.31 >= 0.05: not
    cointegrated". The z-score is the spread's latest deviation in standard
    deviations: from the OLS residuals, or from the Kalman forecast error.
    """
    ok = np.isfinite(log_y) & np.isfinite(log_x)
    sessions = int(ok.sum())
    if len(log_y) < p.formation or not ok.all():
        return PairScreen(
            y, x, False, [f"history {sessions}/{p.formation} complete sessions: not tested"],
            sessions=sessions,
        )  # fmt: skip
    test = indicators.engle_granger(log_y, log_x, p.adf_lags)
    hl = indicators.half_life(test.residuals)
    if p.hedge == "kalman":
        noise = max(float(np.var(test.residuals)), 1e-12)  # the spread's own variance
        k = indicators.kalman_hedge(log_y, log_x, p.kalman_delta, noise)
        beta = float(k.beta[-1])
        # Scale today's surprise by the typical past surprise, after a burn-in while the
        # filter learns (its own forecast variance stays wide: beta and alpha are nearly
        # collinear on log prices).
        past = k.error[min(20, len(k.error) // 4) : -1]
        spread = float(np.std(past)) if len(past) > 1 else 0.0
        z = float(k.error[-1] / spread) if spread > 0 else math.nan
    else:
        beta = test.beta
        std = float(np.std(test.residuals))
        z = float(test.residuals[-1] / std) if std > 0 else math.nan
    reasons: list[str] = []
    coint = test.pvalue < p.pvalue_max
    reasons.append(
        f"p = {test.pvalue:.3f} < {p.pvalue_max:g}: cointegrated"
        if coint
        else f"p = {test.pvalue:.3f} >= {p.pvalue_max:g}: not cointegrated"
    )
    fast_enough = p.half_life_min <= hl <= p.half_life_max
    hl_text = "no mean reversion" if math.isinf(hl) else f"{hl:.1f} sessions"
    reasons.append(
        f"half-life {hl_text} within {p.half_life_min:g}-{p.half_life_max:g}"
        if fast_enough
        else f"half-life {hl_text} outside {p.half_life_min:g}-{p.half_life_max:g}"
    )
    return PairScreen(
        y, x, coint and fast_enough and math.isfinite(z), reasons,
        test.pvalue, test.tstat, beta, hl, z, sessions,
    )  # fmt: skip


def _key(y: str, x: str) -> str:
    return f"{y}/{x}"


@register_strategy
class PairsCoint:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="pairs_coint",
        name="Cointegrated Pairs",
        family="stat_arb",
        summary=(
            "Trade the spread of pairs that pass a rolling cointegration screen: in at "
            "|z| > 2, out at 0.5, stop at 4 or when the link breaks."
        ),
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Gatev, E., Goetzmann, W. & Rouwenhorst, K. G.",
                year=2006,
                title="Pairs Trading: Performance of a Relative-Value Arbitrage Rule",
            ),
            Reference(
                authors="Chan, E.",
                year=2013,
                title="Algorithmic Trading: Winning Strategies and Their Rationale",
            ),
            Reference(
                authors="Engle, R. F. & Granger, C. W. J.",
                year=1987,
                title="Co-Integration and Error Correction: Representation, Estimation, "
                "and Testing",
            ),
        ],
        data_requirements=["daily_ohlcv", "pair"],
        default_universe="pairs_candidates",
        can_short=True,
        rules_md=(
            "After every close, for each pair (y, x) on the last `formation` log adjusted "
            "closes:\n\n"
            "1. **Screen:** Engle-Granger test (OLS of log y on log x, then an ADF with "
            "`adf_lags` lags on the residuals; MacKinnon p-value) and the AR(1) half-life "
            "of the residual spread. The pair passes when p < `pvalue_max` and the "
            "half-life is within [`half_life_min`, `half_life_max`].\n"
            "2. **z-score:** latest residual / its standard deviation (OLS), or the Kalman "
            "forecast error / the standard deviation of the window's earlier errors.\n"
            "3. **Flat and passing:** z < -`entry_z` buys the spread (long y, short x); "
            "z > `entry_z` sells it.\n"
            "4. **Open:** close when |z| < `exit_z`; cut when |z| > `stop_z` or the p-value "
            "rises above `break_pvalue`.\n\n"
            "Each pair gets 1/(number of pairs) of gross exposure, half per leg, "
            "dollar-neutral. The hedge ratio drives the signal, not the sizing. Requires "
            "shorting."
        ),
        failure_modes=[
            "Structural breaks: a merger, a scandal or a new regulation ends the link for good.",
            "Divergence is often information, not noise: the stop at |z| > 4 loses.",
            "The rolling screen is a search over pairs: a p-value below 0.05 happens by "
            "chance 1 time in 20.",
            "Short legs pay borrow fees and dividends to the lender.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = PairsCointParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return params_as(params, PairsCointParams).formation

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState({"open": {}})

    def requires_short(self, params: BaseModel) -> bool:
        return True

    def required_symbols(self, params: BaseModel) -> list[str]:
        p = params_as(params, PairsCointParams)
        return sorted({s for pair in p.pairs for s in pair})

    def setup_problem(self, params: BaseModel) -> str | None:
        if not params_as(params, PairsCointParams).pairs:
            return "no pairs: list them, or use a universe with candidate pairs"
        return None

    def bind_universe_pairs(self, params: BaseModel, pairs: list[tuple[str, str]]) -> BaseModel:
        """Fill empty ``pairs`` with the universe's candidates (frozen into the run config)."""
        p = params_as(params, PairsCointParams)
        if p.pairs or not pairs:
            return p
        return p.model_copy(update={"pairs": [_pair(list(pair)) for pair in pairs]})

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        p = params_as(params, PairsCointParams)
        if not p.pairs:
            raise ValueError("pairs_coint needs pairs: give them or use a universe with pairs")
        missing = [s for s in self.required_symbols(p) if s not in view.symbols]
        if missing:
            raise ValueError(f"pairs_coint needs {', '.join(missing)} in the run")
        open_trades: dict[str, int] = state.values["open"]
        gross = 1.0 / len(p.pairs)
        weights: dict[str, float] = {}
        reasons: dict[str, list[str]] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        for y, x in p.pairs:
            key = _key(y, x)
            screen = screen_pair(
                y,
                x,
                np.log(view.history(y, "close", p.formation)),
                np.log(view.history(x, "close", p.formation)),
                p,
            )
            stats = {
                "pvalue": screen.pvalue,
                "beta": screen.beta,
                "half_life": screen.half_life,
                "z": screen.zscore,
            }
            finite = {k: v for k, v in stats.items() if math.isfinite(v)}
            for symbol in (y, x):
                diagnostics.setdefault(symbol, {}).update(
                    {f"{key}.{k}": v for k, v in finite.items()}
                )
            z = screen.zscore
            side = open_trades.get(key)
            label = f"{key} z {z:+.2f}" if math.isfinite(z) else key
            if side is not None:
                if not math.isfinite(z):
                    verdict = f"{label}: no valid spread today, hold"
                elif abs(z) > p.stop_z:
                    verdict, side = f"{label}: |z| > {p.stop_z:g}, stop out", None
                elif screen.pvalue > p.break_pvalue:
                    verdict = f"{label}: p = {screen.pvalue:.3f} > {p.break_pvalue:g}, link broken"
                    side = None
                elif abs(z) < p.exit_z:
                    verdict, side = f"{label}: |z| < {p.exit_z:g}, spread reverted, close", None
                else:
                    verdict = f"{label}: hold the spread"
            elif not screen.passed:
                verdict = f"{label}: {screen.summary}, no trade"
            elif z < -p.entry_z:
                side, verdict = 1, f"{label} < -{p.entry_z:g} ({screen.summary}): buy the spread"
            elif z > p.entry_z:
                side, verdict = -1, f"{label} > {p.entry_z:g} ({screen.summary}): sell the spread"
            else:
                verdict = f"{label} within +-{p.entry_z:g}: no trade"
            if side is None:
                open_trades.pop(key, None)
            else:
                open_trades[key] = side
                weights[y] = weights.get(y, 0.0) + side * gross / 2
                weights[x] = weights.get(x, 0.0) - side * gross / 2
                legs = f"long {y} / short {x}" if side > 0 else f"short {y} / long {x}"
                verdict += f" ({legs}, {gross / 2:.1%} each)"
            for symbol in (y, x):
                reasons.setdefault(symbol, []).append(verdict)
        return TargetPortfolio(
            view.as_of,
            {s: w for s, w in weights.items() if w != 0.0},
            {s: "; ".join(r) for s, r in reasons.items()},
            diagnostics,
        )
