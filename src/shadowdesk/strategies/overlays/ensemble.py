"""Ensemble: combine the sleeves of a composite into one portfolio."""

from __future__ import annotations

import math
from typing import ClassVar, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.dataview import DataView, FloatArray
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies import indicators
from shadowdesk.strategies.overlays.sdk import (
    OverlayContext,
    OverlayMeta,
    SleeveInfo,
    register_overlay,
)
from shadowdesk.strategies.sdk import Reference, StrategyState, params_as

TRADING_DAYS = 252

RATIONALE = """\
Diversifying across strategies is cheaper than diversifying across markets:
a trend sleeve and a short-term reversion sleeve often make money at different
times, so the combination is smoother than either. How the capital is split
matters. Equal weight gives each sleeve the same money, which lets the most
volatile sleeve dominate the risk. Equal risk gives each sleeve the same
expected volatility instead: a sleeve's budget is inversely proportional to the
ex-ante volatility of its own portfolio, estimated with an exponentially
weighted covariance of recent returns. Agreement scaling sizes a symbol down
when the sleeves disagree on it and keeps it when they agree. A sleeve that is
flat keeps its budget in cash rather than handing it to the others. Each
position keeps its attribution: the reason lists every sleeve's contribution.
"""

Method = Literal["equal_risk", "equal_weight", "agreement"]


class EnsembleParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    method: Method = Field(
        default="equal_risk",
        description="equal_risk: budget 1/vol per sleeve; equal_weight: 1/K; "
        "agreement: 1/K, scaled down where sleeves disagree",
    )
    vol_lookback: int = Field(
        default=126, ge=21, le=756, description="Sessions of returns behind the vol estimate"
    )
    ewma_lambda: float = Field(
        default=0.94, gt=0.5, lt=1.0, description="EWMA decay of the covariance (RiskMetrics)"
    )


def portfolio_vol(view: DataView, weights: dict[str, float], lookback: int, lam: float) -> float:
    """Annualised ex-ante volatility of ``weights`` from an EWMA covariance (NaN if unknown)."""
    if not weights:
        return 0.0
    symbols = list(weights)
    closes = view.matrix("close", lookback + 1, symbols=symbols)
    if len(closes) < 22:
        return math.nan
    with np.errstate(divide="ignore", invalid="ignore"):
        returns: FloatArray = closes[1:] / closes[:-1] - 1.0
    cov = indicators.ewma_cov(returns, lam, min(20, len(returns)))
    w = np.array([weights[s] for s in symbols])
    variance = float(w @ cov @ w)
    return math.sqrt(max(variance, 0.0) * TRADING_DAYS)


@register_overlay
class Ensemble:
    meta: ClassVar[OverlayMeta] = OverlayMeta(
        id="ensemble",
        name="Ensemble of sleeves",
        stage="combine",
        summary="Combine sleeves: equal risk (default), equal weight or agreement-scaled.",
        rationale_md=RATIONALE,
        rules_md=(
            "With K sleeves, after every close:\n\n"
            "- **equal_weight:** each sleeve's weights x 1/K.\n"
            "- **equal_risk:** sleeve k's ex-ante volatility s_k = sqrt(w_k' S w_k x 252), "
            "with S the EWMA covariance (`ewma_lambda`) of the last `vol_lookback` daily "
            "returns. Active (non-flat) sleeves get (1/s_k) / sum(1/s_j) x (active / K); a "
            "flat sleeve's share stays in cash.\n"
            "- **agreement:** 1/K, then each symbol x |sum of signs| / number of sleeves "
            "holding it.\n\n"
            "The combined weight of a symbol is the sum of the scaled sleeve weights."
        ),
        references=[
            Reference(
                authors="Asness, C., Frazzini, A. & Pedersen, L. H.",
                year=2012,
                title="Leverage Aversion and Risk Parity",
            ),
        ],
    )
    Params: ClassVar[type[BaseModel]] = EnsembleParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return params_as(params, EnsembleParams).vol_lookback + 1

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def combine(
        self,
        view: DataView,
        sleeves: list[tuple[SleeveInfo, TargetPortfolio]],
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        p = params_as(params, EnsembleParams)
        k = len(sleeves)
        scalars = {info.label: 1.0 / k for info, _ in sleeves}
        if p.method == "equal_risk":
            vols = {
                info.label: portfolio_vol(view, dict(t.weights), p.vol_lookback, p.ewma_lambda)
                for info, t in sleeves
                if t.weights
            }
            usable = {label: v for label, v in vols.items() if math.isfinite(v) and v > 0}
            if usable:
                inverse = {label: 1.0 / v for label, v in usable.items()}
                total = sum(inverse.values())
                share = len(usable) / k
                scalars = {info.label: 0.0 for info, _ in sleeves}
                scalars |= {label: inv / total * share for label, inv in inverse.items()}
                for label, v in usable.items():
                    ctx.trace[f"ensemble.{label}.vol"] = v
        combined: dict[str, float] = {}
        parts: dict[str, list[str]] = {}
        diagnostics: dict[str, dict[str, float]] = {}
        signs: dict[str, list[int]] = {}
        for info, target in sleeves:
            s = scalars[info.label]
            ctx.trace[f"ensemble.{info.label}.scalar"] = s
            ctx.trace[f"sleeve.{info.label}.gross"] = s * target.gross
            for symbol, w in target.weights.items():
                combined[symbol] = combined.get(symbol, 0.0) + s * w
                signs.setdefault(symbol, []).append(1 if w > 0 else -1)
                parts.setdefault(symbol, []).append(
                    f"[{info.label} {w:+.1%} x {s:.2f}] {target.reasons.get(symbol, '')}"
                )
                d = diagnostics.setdefault(symbol, {})
                d[f"sleeve.{info.label}.weight"] = w
                d |= {
                    f"{info.label}.{key}": v
                    for key, v in target.diagnostics.get(symbol, {}).items()
                }
        notes: dict[str, str] = {}
        if p.method == "agreement":
            for symbol, ss in signs.items():
                factor = abs(sum(ss)) / len(ss)
                if factor < 1.0:
                    combined[symbol] *= factor
                    notes[symbol] = f"sleeves disagree: x {factor:.2f}"
        weights = {s: max(-1.0, min(1.0, w)) for s, w in combined.items() if abs(w) > 1e-12}
        reasons: dict[str, str] = {}
        for symbol, texts in parts.items():
            head = f"ensemble {p.method}: {combined.get(symbol, 0.0):+.1%}"
            if symbol in notes:
                head += f" ({notes[symbol]})"
            reasons[symbol] = f"{head} <- " + " || ".join(texts)
        return TargetPortfolio(view.as_of, weights, reasons, diagnostics)
