"""How sure can one be of a run's metrics? A stationary block bootstrap.

A backtest is one history. Resampling its daily returns gives other histories
the same strategy could plausibly have had, and the spread of a metric over them
says how much of its value is luck. Returns are resampled in blocks of random
length (Politis & Romano, 1994), so that the runs of calm and of turbulent days,
which make drawdowns deep, survive the shuffling.
"""

from __future__ import annotations

import math

import numpy as np
from arch.bootstrap import StationaryBootstrap, optimal_block_length

from shadowdesk.analytics.drawdowns import max_drawdown
from shadowdesk.analytics.metrics import FloatArray, cagr, sharpe_ratio
from shadowdesk.validation.models import BootstrapResult, Interval

MIN_RETURNS = 60
"""About a quarter of a year: with less, there is too little history to resample."""

_FLAT = 1e-12
"""Returns this close to each other differ by floating-point noise only."""


def _is_flat(returns: FloatArray) -> bool:
    return bool(np.ptp(returns) <= _FLAT)


def _path_metrics(
    returns: FloatArray, risk_free_daily: float
) -> tuple[float | None, float | None, float]:
    """CAGR, annualised Sharpe and maximum drawdown of one path of daily returns.

    The path starts from a capital of 1, so a loss on the first day is already a
    drawdown. A flat path has no Sharpe ratio: its deviation is only noise.
    """
    equity = np.cumprod(1.0 + returns)
    return (
        cagr(float(equity[-1]), 1.0, len(returns)),
        None if _is_flat(returns) else sharpe_ratio(returns, risk_free_daily),
        max_drawdown(np.concatenate(([1.0], equity))),
    )


def _block_length(returns: FloatArray) -> float:
    """Mean block length suited to the autocorrelation of the returns, at least 1 day."""
    with np.errstate(divide="ignore", invalid="ignore"):
        block = float(optimal_block_length(returns)["stationary"].iloc[0])
    return block if math.isfinite(block) and block >= 1.0 else 1.0


def _interval(estimate: float | None, values: list[float], confidence: float) -> Interval:
    low: float | None = None
    high: float | None = None
    if values:
        tail = (1.0 - confidence) / 2.0
        bounds = np.quantile(values, [tail, 1.0 - tail])
        low, high = float(bounds[0]), float(bounds[1])
    return Interval(estimate=estimate, low=low, high=high)


def bootstrap_intervals(
    returns: FloatArray,
    *,
    risk_free_daily: float,
    paths: int,
    seed: int,
    confidence: float = 0.95,
) -> BootstrapResult | None:
    """Percentile intervals of CAGR, Sharpe and maximum drawdown of daily ``returns``.

    ``returns`` are the run's simple daily returns, the first one against its
    start capital; ``risk_free_daily`` is its daily cash rate. The estimates are
    those of the series itself, the intervals those of ``paths`` resampled
    histories of the same length, reproducible from ``seed``. A resampled
    history that loses everything counts as a CAGR and a drawdown of -100 %
    (leaving it out would flatter the result); one without a Sharpe ratio is
    left out of that interval only.

    ``None`` when there is nothing to resample: fewer than 60 returns, a flat
    series, or values that are not finite.
    """
    series = np.asarray(returns, dtype=np.float64)
    if len(series) < MIN_RETURNS or not np.isfinite(series).all() or _is_flat(series):
        return None
    block = _block_length(series)
    # arch annotates the block size as int, but the stationary bootstrap takes a mean length.
    resampler = StationaryBootstrap(block, series, seed=seed)  # type: ignore[arg-type]

    cagrs: list[float] = []
    sharpes: list[float] = []
    drawdowns: list[float] = []
    for (path, *_), _ in resampler.bootstrap(paths):
        # A day cannot lose more than everything: once wiped out, equity stays at 0.
        growth, sharpe, drawdown = _path_metrics(
            np.maximum(np.asarray(path, dtype=np.float64), -1.0), risk_free_daily
        )
        cagrs.append(-1.0 if growth is None else growth)
        if sharpe is not None:
            sharpes.append(sharpe)
        drawdowns.append(drawdown)

    growth, sharpe, drawdown = _path_metrics(series, risk_free_daily)
    return BootstrapResult(
        paths=paths,
        block_length=block,
        confidence=confidence,
        cagr=_interval(growth, cagrs, confidence),
        sharpe=_interval(sharpe, sharpes, confidence),
        max_drawdown=_interval(drawdown, drawdowns, confidence),
    )
